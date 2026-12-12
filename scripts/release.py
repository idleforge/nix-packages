from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


INITIAL_TAG = "v0.1.0"
SHA = re.compile(r"[0-9a-f]{40}")
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


class ReleaseError(RuntimeError):
    pass


def command(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def version(tag: str) -> tuple[int, int, int]:
    match = TAG.fullmatch(tag)
    if not match:
        raise ReleaseError(f"Unsupported release tag: {tag}")
    major, minor, patch = map(int, match.groups())
    return major, minor, patch


def require_series(tag: str) -> None:
    major, minor, _ = version(tag)
    if (major, minor) != (0, 1):
        raise ReleaseError(f"Unexpected release series: {tag}")


def revision(value: str) -> str:
    if not SHA.fullmatch(value):
        raise ReleaseError(f"Invalid revision: {value}")
    return value


@dataclass(frozen=True)
class Release:
    tag: str
    revision: str

    def __post_init__(self) -> None:
        require_series(self.tag)
        revision(self.revision)


@dataclass(frozen=True)
class Plan:
    revision: str
    tag: str
    baseline: Release | None

    def __post_init__(self) -> None:
        revision(self.revision)
        if self.tag != next_tag(self.baseline):
            raise ReleaseError("Plan tag does not advance its baseline")

    @classmethod
    def decode(cls, value: str) -> Plan:
        payload = json.loads(value)
        if payload["baseline"] is not None:
            payload["baseline"] = Release(**payload["baseline"])
        return cls(**payload)


def next_tag(baseline: Release | None) -> str:
    if baseline is None:
        return INITIAL_TAG
    major, minor, patch = version(baseline.tag)
    return f"v{major}.{minor}.{patch + 1}"


def releases(tags: list[dict], records: list[dict], pending: Release | None = None) -> tuple[Release, ...]:
    refs: dict[str, str] = {}
    for tag in tags:
        name = tag["name"]
        require_series(name)
        if name in refs:
            raise ReleaseError(f"Duplicate tag: {name}")
        refs[name] = revision(tag["commit"]["sha"])

    if pending and pending.tag in refs and refs[pending.tag] != pending.revision:
        raise ReleaseError(f"Publication tag targets the wrong revision: {pending.tag}")

    published: dict[str, Release] = {}
    seen: set[str] = set()
    for record in records:
        name = record["tag_name"]
        require_series(name)
        if (record.get("immutable") is not True or record.get("draft") is not False
                or record.get("prerelease") is not False):
            raise ReleaseError(f"Release is not published, stable and immutable: {name}")
        if name in seen:
            raise ReleaseError(f"Missing or duplicate release tag: {name}")
        seen.add(name)
        if name not in refs:
            if pending and name == pending.tag:
                continue
            raise ReleaseError(f"Missing or duplicate release tag: {name}")
        published[name] = Release(name, refs[name])
    orphaned = refs.keys() - published.keys()
    if orphaned - ({pending.tag} if pending else set()):
        raise ReleaseError("Tags without immutable releases; operator reconciliation required")
    history = tuple(sorted(published.values(), key=lambda item: version(item.tag), reverse=True))
    for patch, item in enumerate(reversed(history)):
        if item.tag != f"v0.1.{patch}":
            raise ReleaseError("Immutable release sequence has a gap")
    return history


class GitHub:
    def __init__(self, repository: str):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise ReleaseError("Invalid repository")
        self.endpoint = f"repos/{repository}"

    def api(self, path: str, *args: str) -> Any:
        return json.loads(command("gh", "api", f"{self.endpoint}/{path}", *args))

    def pages(self, path: str) -> list[dict]:
        return [item for page in self.api(f"{path}?per_page=100", "--paginate", "--slurp") for item in page]

    def releases(self, pending: Release | None = None) -> tuple[Release, ...]:
        return releases(self.pages("tags"), self.pages("releases"), pending)

    def main(self) -> str:
        return revision(self.api("git/ref/heads/main")["object"]["sha"])

    def create(self, plan: Plan) -> None:
        self.api("releases", "--method", "POST", "-f", f"tag_name={plan.tag}",
                 "-f", f"target_commitish={plan.revision}", "-f", f"name={plan.tag}",
                 "-f", f"body=Qualified source revision: `{plan.revision}`.",
                 "-F", "draft=false", "-F", "prerelease=false", "-f", "make_latest=true")


def clean_head(root: Path) -> str:
    if command("git", "status", "--porcelain", cwd=root):
        raise ReleaseError("Release requires a clean checkout")
    return revision(command("git", "rev-parse", "HEAD", cwd=root))


def graph(root: Path) -> dict:
    result = json.loads(command("nix", "eval", "--json", "--no-update-lock-file",
                                ".#packages", "--apply",
                                'builtins.mapAttrs (_: packages: builtins.mapAttrs '
                                '(_: package: package.drvPath) '
                                '(builtins.removeAttrs packages ["default"]))',
                                cwd=root))
    if not isinstance(result, dict) or not result:
        raise ReleaseError("Empty or invalid product graph")
    for products in result.values():
        if not isinstance(products, dict) or not products:
            raise ReleaseError("Empty or invalid system product graph")
        for product in products.values():
            if (not isinstance(product, str)
                    or not re.fullmatch(r"/nix/store/[a-z0-9]{32}-[^/]+\.drv", product)):
                raise ReleaseError("Invalid product identity")
    return result


def baseline_graph(root: Path, baseline: Release) -> dict:
    command("git", "merge-base", "--is-ancestor", baseline.revision, "HEAD", cwd=root)
    with tempfile.TemporaryDirectory(prefix="release-baseline-") as temp:
        checkout = Path(temp) / "source"
        command("git", "worktree", "add", "--detach", str(checkout), baseline.revision, cwd=root)
        try:
            return graph(checkout)
        finally:
            command("git", "worktree", "remove", "--force", str(checkout), cwd=root)


def qualify(root: Path, github: GitHub, bootstrap: str) -> Plan | None:
    head = clean_head(root)
    if github.main() != head:
        raise ReleaseError("Qualification requires the exact pushed main revision")
    history = github.releases()
    baseline = history[0] if history else None
    if bootstrap and revision(bootstrap) != head:
        raise ReleaseError("Bootstrap approval must identify the exact candidate revision")
    if baseline is None and not bootstrap:
        print("No immutable baseline. Explicit bootstrap approval required.")
        return None
    if baseline is not None:
        if baseline.revision == head:
            print(f"Revision already released as {baseline.tag}")
            return None
        if bootstrap:
            raise ReleaseError("Cannot bootstrap an existing release sequence")

    candidate = graph(root)
    if baseline is not None and candidate == baseline_graph(root, baseline):
        print(f"Product graph unchanged since {baseline.tag}")
        return None

    plan = Plan(head, next_tag(baseline), baseline)
    subprocess.run(["nix", "flake", "check", "--no-update-lock-file"], cwd=root, check=True)
    subprocess.run(["nix", "build", "--no-link", "--no-update-lock-file",
                    ".#repository-quality", ".#devspace", ".#lan-mouse"],
                   cwd=root, check=True)
    lan_mouse = command("nix", "build", "--no-link", "--no-update-lock-file",
                        "--print-out-paths", ".#lan-mouse", cwd=root)
    subprocess.run(["nix", "shell", "--inputs-from", ".", "nixpkgs#python3", "--command",
                    "python3", "nix/packages/lan-mouse/check.py", f"{lan_mouse}/bin/lan-mouse"],
                   cwd=root, check=True)
    if clean_head(root) != plan.revision:
        raise ReleaseError("Candidate changed during qualification")
    print(f"Qualified {plan.tag} at {plan.revision}")
    return plan


def publish(root: Path, github: GitHub, plan: Plan) -> None:
    if clean_head(root) != plan.revision:
        raise ReleaseError("Publisher checkout does not match qualification")
    expected = Release(plan.tag, plan.revision)
    history = github.releases()
    if expected in history:
        print(f"Already published {plan.tag}")
        return
    if (history[0] if history else None) != plan.baseline:
        raise ReleaseError("Release baseline changed after qualification")
    if github.main() != plan.revision:
        raise ReleaseError("Candidate superseded on main; reconcile the new revision")
    create_error = None
    try:
        github.create(plan)
    except subprocess.CalledProcessError as error:
        create_error = error
    for attempt in range(13):
        if attempt:
            time.sleep(5)
        if expected in github.releases(pending=expected):
            print(f"Published {plan.tag} at {plan.revision}")
            return
    if create_error is not None:
        raise create_error
    raise ReleaseError("Publication did not produce the exact immutable release")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("qualify", "publish"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    github = GitHub(os.environ["GITHUB_REPOSITORY"])
    if args.operation == "qualify":
        plan = qualify(root, github, os.environ.get("RELEASE_BOOTSTRAP", ""))
        if plan is not None:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                output.write(f"plan={json.dumps(asdict(plan), separators=(',', ':'))}\n")
    else:
        publish(root, github, Plan.decode(os.environ["RELEASE_PLAN"]))


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, subprocess.CalledProcessError, ValueError, KeyError) as error:
        print(f"Release failed: {error}", file=sys.stderr)
        sys.exit(1)
