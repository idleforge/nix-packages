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


PACKAGES = "v0.1."
QUALITY = "quality-v1.0."
CHANNELS = (PACKAGES, QUALITY)
SHA = re.compile(r"[0-9a-f]{40}")


class ReleaseError(RuntimeError):
    pass


def command(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def series(tag: str) -> str:
    for prefix in CHANNELS:
        if tag.startswith(prefix) and re.fullmatch(r"0|[1-9][0-9]*", tag[len(prefix):]):
            return prefix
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
        series(self.tag)
        revision(self.revision)


@dataclass(frozen=True)
class Plan:
    revision: str
    tag: str
    baseline: Release | None

    def __post_init__(self) -> None:
        revision(self.revision)
        if self.tag != next_tag(self.baseline, series(self.tag)):
            raise ReleaseError("Plan tag does not advance its baseline")

    @classmethod
    def decode(cls, payload: dict) -> Plan:
        if payload["baseline"] is not None:
            payload["baseline"] = Release(**payload["baseline"])
        return cls(**payload)


def next_tag(baseline: Release | None, prefix: str) -> str:
    if baseline is None:
        return prefix + "0"
    if series(baseline.tag) != prefix:
        raise ReleaseError("Baseline belongs to a different channel")
    return prefix + str(int(baseline.tag[len(prefix):]) + 1)


def releases(tags: list[dict], records: list[dict], pending: Release | None = None) -> tuple[Release, ...]:
    refs: dict[str, str] = {}
    for tag in tags:
        name = tag["name"]
        series(name)
        if name in refs:
            raise ReleaseError(f"Duplicate tag: {name}")
        refs[name] = revision(tag["commit"]["sha"])

    if pending and pending.tag in refs and refs[pending.tag] != pending.revision:
        raise ReleaseError(f"Publication tag targets the wrong revision: {pending.tag}")

    published: dict[str, Release] = {}
    seen: set[str] = set()
    for record in records:
        name = record["tag_name"]
        series(name)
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
    history = []
    for prefix in CHANNELS:
        count = sum(tag.startswith(prefix) for tag in published)
        try:
            history.extend(published[prefix + str(i)] for i in reversed(range(count)))
        except KeyError:
            raise ReleaseError("Immutable release sequence has a gap")
    return tuple(history)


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
                 "-f", f"body=Source revision: `{plan.revision}`.",
                 "-F", "draft=false", "-F", "prerelease=false",
                 "-f", "make_latest=true" if series(plan.tag) == PACKAGES else "make_latest=false")


def clean_head(root: Path) -> str:
    if command("git", "status", "--porcelain", cwd=root):
        raise ReleaseError("Release requires a clean checkout")
    return revision(command("git", "rev-parse", "HEAD", cwd=root))


def graph(root: Path, candidate: Path | None = None) -> dict:
    flags = ("--no-update-lock-file",) if candidate is None else (
        "--inputs-from", str(candidate), "--override-input", "nixpkgs", "nixpkgs", "--no-write-lock-file",
    )
    result = json.loads(command("nix", "eval", "--json", *flags,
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
            return graph(checkout, root if series(baseline.tag) == QUALITY else None)
        finally:
            command("git", "worktree", "remove", "--force", str(checkout), cwd=root)


def latest(history: tuple[Release, ...], prefix: str) -> Release | None:
    return next((item for item in history if series(item.tag) == prefix), None)


def products(outputs: dict, prefix: str) -> dict:
    if prefix == PACKAGES:
        return outputs
    return {system: packages["repository-quality"] for system, packages in outputs.items()}


def plan_releases(root: Path, github: GitHub, bootstrap: str) -> list[Plan]:
    head = clean_head(root)
    if github.main() != head:
        raise ReleaseError("Release planning requires the exact pushed main revision")
    history = github.releases()
    if bootstrap and revision(bootstrap) != head:
        raise ReleaseError("Bootstrap approval must identify the exact candidate revision")
    if bootstrap and all(latest(history, prefix) for prefix in CHANNELS):
        raise ReleaseError("Cannot bootstrap an existing release sequence")

    candidate = graph(root)
    plans = []
    for prefix in CHANNELS:
        baseline = latest(history, prefix)
        if baseline is None:
            if not bootstrap:
                print(f"Explicit bootstrap approval required for {prefix}0")
                continue
        else:
            if baseline.revision == head:
                continue
            previous = baseline_graph(root, baseline)
            if products(candidate, prefix) == products(previous, prefix):
                continue
        plan = Plan(head, next_tag(baseline, prefix), baseline)
        print(f"Planned {plan.tag} at {head}")
        plans.append(plan)
    if clean_head(root) != head:
        raise ReleaseError("Candidate changed during planning")
    return plans


def publish(root: Path, github: GitHub, plan: Plan) -> None:
    if clean_head(root) != plan.revision:
        raise ReleaseError("Publisher checkout does not match release plan")
    expected = Release(plan.tag, plan.revision)
    history = github.releases()
    if expected in history:
        print(f"Already published {plan.tag}")
        return
    if latest(history, series(plan.tag)) != plan.baseline:
        raise ReleaseError("Release baseline changed after planning")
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
    parser.add_argument("operation", choices=("plan", "publish"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    github = GitHub(os.environ["GITHUB_REPOSITORY"])
    if args.operation == "plan":
        plans = plan_releases(root, github, os.environ.get("RELEASE_BOOTSTRAP", ""))
        if plans:
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
                payload = json.dumps([asdict(plan) for plan in plans], separators=(',', ':'))
                output.write(f"plan={payload}\n")
    else:
        for payload in json.loads(os.environ["RELEASE_PLAN"]):
            publish(root, github, Plan.decode(payload))


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, subprocess.CalledProcessError, ValueError, KeyError) as error:
        print(f"Release failed: {error}", file=sys.stderr)
        sys.exit(1)
