#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any


CONTRACT = "idleforge.repository-dependency-inventory/v1"
IGNORED_ROOTS = {
    ".agents",
    ".claude",
    ".direnv",
    ".git",
    ".local",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".state",
    ".venv",
    "__pycache__",
    "dist",
    "node_modules",
    "result",
    "target",
}

DISPOSITIONS = {
    "required",
    "conditional",
    "stale",
    "duplicate",
    "invalid",
    "machine-capability",
    "external-service",
    "secret",
    "exempt",
}
OWNERS = {
    "devshell",
    "native-project",
    "test-only",
    "build-release-only",
    "fleet-machine",
    "external",
    "secret",
    "none",
}


def _text(path: Path) -> str:
    try:
        if path.stat().st_size > 2_000_000:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeError):
        return ""


def _visible_files(root: Path) -> list[Path]:
    """List repository files without descending into generated or hidden caches."""
    files: list[Path] = []
    for directory, subdirectories, filenames in os.walk(root):
        subdirectories[:] = [name for name in subdirectories if name not in IGNORED_ROOTS]
        for filename in filenames:
            if filename in IGNORED_ROOTS:
                continue
            path = Path(directory) / filename
            if path.is_file():
                files.append(path)
    return sorted(files, key=lambda item: item.relative_to(root).as_posix())


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _add_dependency(
    dependencies: dict[str, dict[str, Any]],
    dependency_id: str,
    name: str,
    kind: str,
    suggested_owner: str,
    evidence: str,
) -> None:
    dependency = dependencies.setdefault(
        dependency_id,
        {
            "id": dependency_id,
            "name": name,
            "kind": kind,
            "suggestedOwner": suggested_owner,
            "evidence": [],
        },
    )
    if evidence not in dependency["evidence"]:
        dependency["evidence"].append(evidence)


def _has_path(files: set[str], path: str) -> bool:
    return path in files


def _has_prefix(files: set[str], prefix: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for path in files)


def _manifest_paths(files: set[str]) -> list[str]:
    names = {
        "Cargo.lock",
        "Cargo.toml",
        "Dockerfile",
        "compose.yaml",
        "compose.yml",
        "docker-compose.yaml",
        "docker-compose.yml",
        "go.mod",
        "go.sum",
        "gradle.properties",
        "package-lock.json",
        "package.json",
        "pnpm-lock.yaml",
        "pnpm-workspace.yaml",
        "pyproject.toml",
        "requirements.txt",
        "settings.gradle",
        "settings.gradle.kts",
        "uv.lock",
        "yarn.lock",
    }
    result = []
    for path in sorted(files):
        basename = Path(path).name
        if basename in names or basename.startswith("build.gradle"):
            result.append(path)
    return result


def _lock_paths(files: set[str]) -> list[str]:
    lock_names = {
        "Cargo.lock",
        "flake.lock",
        "gradle.lockfile",
        "go.sum",
        "package-lock.json",
        "pnpm-lock.yaml",
        "uv.lock",
        "verification-metadata.xml",
        "yarn.lock",
    }
    return sorted(path for path in files if Path(path).name in lock_names)


def _command_sources(root: Path, file_paths: list[Path]) -> dict[str, str]:
    sources: dict[str, str] = {}
    for path in file_paths:
        relative = _relative(root, path)
        if (
            relative.startswith("scripts/")
            or relative.startswith(".github/workflows/")
            or relative in {"Makefile", "justfile", "package.json", "pyproject.toml"}
        ):
            sources[relative] = _text(path)
    return sources


def _commands(root: Path, file_paths: list[Path]) -> list[dict[str, Any]]:
    executables = (
        "adb",
        "actionlint",
        "biome",
        "cargo",
        "cmake",
        "direnv",
        "docker",
        "gh",
        "git",
        "go",
        "gradle",
        "java",
        "lychee",
        "markdown-prose",
        "mypy",
        "nix",
        "node",
        "npm",
        "pnpm",
        "podman",
        "prettier",
        "pytest",
        "ruff",
        "shellcheck",
        "uv",
        "vitest",
        "yarn",
    )
    commands = []
    for source, content in _command_sources(root, file_paths).items():
        found = sorted(
            executable
            for executable in executables
            if re.search(rf"(?<![A-Za-z0-9_.-]){re.escape(executable)}(?![A-Za-z0-9_.-])", content)
        )
        if found:
            commands.append({"source": source, "executables": found})
    return commands


def _platform_constraints(root: Path, files: set[str]) -> list[str]:
    constraints: list[str] = []
    development = root / "repository-development.json"
    if development.is_file():
        try:
            value = json.loads(development.read_text(encoding="utf-8"))
            systems = value.get("systems", []) if isinstance(value, dict) else []
            if isinstance(systems, list):
                constraints.extend(str(system) for system in systems if isinstance(system, str))
        except (OSError, json.JSONDecodeError):
            pass
    if any(Path(path).name.startswith("build.gradle") for path in files):
        gradle_text = "\n".join(
            _text(root / path) for path in files if Path(path).name.startswith("build.gradle")
        )
        if "compileSdk" in gradle_text:
            constraints.append("android")
    return sorted(set(constraints))


def _detect_dependencies(root: Path, file_paths: list[Path]) -> list[dict[str, Any]]:
    files = {_relative(root, path) for path in file_paths}
    dependencies: dict[str, dict[str, Any]] = {}
    command_sources = _command_sources(root, file_paths)
    combined_commands = "\n".join(command_sources.values())

    pyproject_paths = sorted(path for path in files if Path(path).name == "pyproject.toml")
    requirements_paths = sorted(path for path in files if Path(path).name == "requirements.txt")
    uv_lock_paths = sorted(path for path in files if Path(path).name == "uv.lock")
    python_manifest = bool(pyproject_paths or requirements_paths)
    python_commands = [
        source
        for source, content in command_sources.items()
        if re.search(r"(?<![A-Za-z0-9_.-])python(?:3(?:\.\d+)?)?(?![A-Za-z0-9_.-])", content)
    ]
    if python_manifest:
        _add_dependency(dependencies, "runtime.python", "Python", "runtime", "devshell", "python manifest")
    for source in python_commands:
        _add_dependency(dependencies, "runtime.python", "Python", "runtime", "devshell", source)
    for path in pyproject_paths:
        _add_dependency(
            dependencies,
            "native-graph.python",
            "Python project dependency graph",
            "native-project",
            "native-project",
            path,
        )
    for path in requirements_paths:
        _add_dependency(
            dependencies,
            "native-graph.python-requirements",
            "Python requirements dependency graph",
            "native-project",
            "native-project",
            path,
        )
    for path in uv_lock_paths:
        _add_dependency(dependencies, "package-manager.uv", "uv", "package-manager", "devshell", path)
    if not uv_lock_paths and re.search(r"\buv\b", combined_commands):
        _add_dependency(dependencies, "package-manager.uv", "uv", "package-manager", "devshell", "command:uv")

    package_json_paths = sorted(path for path in files if Path(path).name == "package.json")
    if package_json_paths:
        _add_dependency(dependencies, "runtime.node", "Node.js", "runtime", "devshell", package_json_paths[0])
        _add_dependency(
            dependencies,
            "native-graph.node",
            "Node project dependency graph",
            "native-project",
            "native-project",
            package_json_paths[0],
        )
        for path in package_json_paths:
            package_json = _text(root / path)
            if re.search(r'"packageManager"\s*:\s*"pnpm@', package_json):
                _add_dependency(dependencies, "package-manager.pnpm", "pnpm", "package-manager", "devshell", f"{path}:packageManager")
    pnpm_lock_paths = sorted(path for path in files if Path(path).name == "pnpm-lock.yaml")
    yarn_lock_paths = sorted(path for path in files if Path(path).name == "yarn.lock")
    npm_lock_paths = sorted(path for path in files if Path(path).name == "package-lock.json")
    for path in pnpm_lock_paths:
        _add_dependency(dependencies, "package-manager.pnpm", "pnpm", "package-manager", "devshell", path)
    for path in yarn_lock_paths:
        _add_dependency(dependencies, "package-manager.yarn", "Yarn", "package-manager", "devshell", path)
    for path in npm_lock_paths:
        _add_dependency(dependencies, "package-manager.npm", "npm", "package-manager", "devshell", path)

    go_mod_paths = sorted(path for path in files if Path(path).name == "go.mod")
    for path in go_mod_paths:
        _add_dependency(dependencies, "runtime.go", "Go", "runtime", "devshell", path)
        _add_dependency(dependencies, "package-manager.go-modules", "Go modules", "native-project", "native-project", path)
    cargo_toml_paths = sorted(path for path in files if Path(path).name == "Cargo.toml")
    for path in cargo_toml_paths:
        _add_dependency(dependencies, "runtime.rust", "Rust", "runtime", "devshell", path)
        _add_dependency(dependencies, "package-manager.cargo", "Cargo", "package-manager", "devshell", path)
        _add_dependency(dependencies, "native-graph.rust", "Rust crate dependency graph", "native-project", "native-project", path)

    gradle_files = sorted(path for path in files if Path(path).name.startswith("build.gradle"))
    if _has_path(files, "settings.gradle") or _has_path(files, "settings.gradle.kts") or gradle_files:
        _add_dependency(dependencies, "runtime.java", "JDK", "runtime", "devshell", "Gradle project")
        _add_dependency(dependencies, "build.gradle", "Gradle", "build-system", "devshell", "Gradle project")
        _add_dependency(dependencies, "native-graph.gradle", "Gradle dependency graph", "native-project", "native-project", "Gradle project")
        gradle_text = "\n".join(_text(root / path) for path in gradle_files)
        sdk = re.search(r"compileSdk\s*(?:=)?\s*(\d+)", gradle_text)
        if sdk:
            _add_dependency(dependencies, "sdk.android", "Android SDK", "sdk", "devshell", f"compileSdk={sdk.group(1)}")
        ndk = re.search(r"ndkVersion\s*=\s*[\"']([^\"']+)[\"']", gradle_text)
        if ndk:
            _add_dependency(dependencies, "sdk.android-ndk", "Android NDK", "sdk", "devshell", f"ndkVersion={ndk.group(1)}")
        cmake = re.search(r"cmake\s*\{[^}]*version\s*=\s*[\"']([^\"']+)[\"']", gradle_text, re.DOTALL)
        if cmake:
            _add_dependency(dependencies, "build.cmake", "CMake", "build-system", "devshell", f"cmakeVersion={cmake.group(1)}")

    for source, content in command_sources.items():
        if re.search(r"\badb\b", content):
            _add_dependency(
                dependencies,
                "sdk.android-platform-tools",
                "Android SDK platform tools",
                "sdk",
                "devshell",
                source,
            )
        if re.search(
            r"\badb\b[^\n]*(?:-s|devices|install|shell|logcat|push|pull|get-state)",
            content,
        ):
            _add_dependency(
                dependencies,
                "machine.android-adb-target",
                "Android ADB target",
                "machine-capability",
                "fleet-machine",
                source,
            )

    compose_files = [
        path
        for path in ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
        if path in files
    ]
    if compose_files or _has_path(files, "Dockerfile"):
        _add_dependency(
            dependencies,
            "service.container-runtime",
            "Container runtime",
            "machine-capability",
            "fleet-machine",
            compose_files[0] if compose_files else "Dockerfile",
        )

    if _has_prefix(files, "custom_components"):
        _add_dependency(dependencies, "ecosystem.home-assistant", "Home Assistant", "ecosystem", "test-only", "custom_components/")
    if _has_prefix(files, "docs") or any(path.lower().endswith(".md") for path in files):
        _add_dependency(dependencies, "profile.documentation", "Markdown documentation", "documentation", "devshell", "Markdown files")
    if _has_prefix(files, "generated"):
        _add_dependency(dependencies, "artifact.generated-bundle", "Generated bundle", "generated-artifact", "build-release-only", "generated/")

    command_detectors = (
        (r"\bpytest\b", "test.pytest", "pytest", "test", "test-only"),
        (r"\bruff\b", "lint.ruff", "Ruff", "lint", "devshell"),
        (r"\bmypy\b", "typecheck.mypy", "mypy", "typecheck", "devshell"),
        (r"\bpyright\b", "typecheck.pyright", "Pyright", "typecheck", "devshell"),
        (r"\bbiome\b", "lint.biome", "Biome", "lint", "devshell"),
        (r"\beslint\b", "lint.eslint", "ESLint", "lint", "devshell"),
        (r"\bprettier\b", "format.prettier", "Prettier", "format", "devshell"),
        (r"\bvitest\b", "test.vitest", "Vitest", "test", "test-only"),
        (r"\bjest\b", "test.jest", "Jest", "test", "test-only"),
        (r"\bplaywright\b", "test.playwright", "Playwright", "browser-test", "test-only"),
        (r"\bshellcheck\b", "lint.shellcheck", "ShellCheck", "lint", "devshell"),
        (r"\bactionlint\b", "lint.actionlint", "actionlint", "lint", "devshell"),
        (r"\blychee\b", "docs.lychee", "Lychee", "documentation", "devshell"),
        (r"\bmarkdown-prose\b", "lint.markdown-prose", "Markdown Pro", "lint", "devshell"),
    )
    for pattern, dependency_id, name, kind, owner in command_detectors:
        for source, content in command_sources.items():
            if re.search(pattern, content, re.IGNORECASE):
                _add_dependency(dependencies, dependency_id, name, kind, owner, source)

    for dependency in dependencies.values():
        dependency["evidence"].sort()
    return sorted(dependencies.values(), key=lambda item: item["id"])


def _profiles(root: Path, files: set[str], dependencies: list[dict[str, Any]]) -> list[str]:
    profiles = ["repository-neutral"]
    dependency_ids = {item["id"] for item in dependencies}
    if "runtime.python" in dependency_ids:
        profiles.append("python")
    if any(Path(path).name == "package.json" for path in files):
        profiles.append("typescript-node")
    if "runtime.rust" in dependency_ids:
        profiles.append("rust")
    if "runtime.go" in dependency_ids:
        profiles.append("go")
    if "sdk.android" in dependency_ids:
        profiles.append("android")
    if _has_prefix(files, "docs") and not any(profile in profiles for profile in ("python", "typescript-node", "rust")):
        profiles.append("documentation")
    return profiles


def _canonical_surfaces(root: Path, files: set[str]) -> dict[str, bool]:
    flake_text = _text(root / "flake.nix") if "flake.nix" in files else ""
    return {
        "flake": "flake.nix" in files,
        "flakeLock": "flake.lock" in files,
        "direnv": ".envrc" in files and "use flake" in _text(root / ".envrc"),
        "repositoryDevelopment": "repository-development.json" in files,
        "validation": "scripts/validate" in files,
        "markdownProse": ".markdown-prose.toml" in files and (
            "repository-markdown" in flake_text or "markdown-prose" in "\n".join(_text(root / path) for path in files if path.startswith("scripts/"))
        ),
        "repositoryAuth": "agents.runtime.repository-auth" in flake_text,
    }


def _validate_classification(classification: dict[str, Any]) -> None:
    if classification.get("disposition") not in DISPOSITIONS:
        raise ValueError(f"invalid dependency disposition: {classification.get('disposition')}")
    if classification.get("owner") not in OWNERS:
        raise ValueError(f"invalid dependency owner: {classification.get('owner')}")
    if not isinstance(classification.get("rationale"), str) or not classification["rationale"].strip():
        raise ValueError(f"dependency classification rationale is required: {classification.get('id')}")


def _declared_dependencies(previous: dict[str, Any] | None) -> list[dict[str, Any]]:
    if previous is None:
        return []
    raw = previous.get("declaredDependencies", [])
    if not isinstance(raw, list):
        raise ValueError("declaredDependencies must be a list")
    declared: list[dict[str, Any]] = []
    ids: set[str] = set()
    for dependency in raw:
        if not isinstance(dependency, dict):
            raise ValueError("declaredDependencies entries must be objects")
        dependency_id = dependency.get("id")
        if not isinstance(dependency_id, str) or not dependency_id:
            raise ValueError("declared dependency id is required")
        if dependency_id in ids:
            raise ValueError(f"duplicate declared dependency id: {dependency_id}")
        ids.add(dependency_id)
        if not isinstance(dependency.get("name"), str) or not dependency["name"].strip():
            raise ValueError(f"declared dependency name is required: {dependency_id}")
        if not isinstance(dependency.get("kind"), str) or not dependency["kind"].strip():
            raise ValueError(f"declared dependency kind is required: {dependency_id}")
        if dependency.get("suggestedOwner") not in OWNERS:
            raise ValueError(f"invalid declared dependency owner: {dependency_id}")
        evidence = dependency.get("evidence")
        if (
            not isinstance(evidence, list)
            or not evidence
            or not all(isinstance(item, str) and item.strip() for item in evidence)
        ):
            raise ValueError(f"declared dependency evidence is required: {dependency_id}")
        declared.append(dependency)
    return sorted(declared, key=lambda item: item["id"])


def _proposed_state(
    profiles: list[str],
    dependencies: list[dict[str, Any]],
    classifications: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, str]], list[dict[str, str]]]:
    dependency_ids = {item["id"] for item in dependencies}
    classified = {item["id"]: item for item in classifications if item.get("id") in dependency_ids}
    groups: dict[str, list[str]] = {
        "devShellDependencies": [],
        "nativeProjectDependencies": [],
        "testDependencies": [],
        "buildReleaseDependencies": [],
        "machineCapabilities": [],
        "externalServices": [],
        "secrets": [],
        "removals": [],
    }
    exclusions: list[dict[str, str]] = []
    unresolved: list[dict[str, str]] = []
    owner_groups = {
        "devshell": "devShellDependencies",
        "native-project": "nativeProjectDependencies",
        "test-only": "testDependencies",
        "build-release-only": "buildReleaseDependencies",
    }
    for dependency in dependencies:
        dependency_id = dependency["id"]
        classification = classified.get(dependency_id)
        if classification is None:
            unresolved.append(
                {
                    "id": dependency_id,
                    "reason": "Detected dependency has not been reviewed and classified.",
                }
            )
            continue
        _validate_classification(classification)
        disposition = classification["disposition"]
        owner = classification["owner"]
        if disposition in {"required", "conditional"} and owner in owner_groups:
            groups[owner_groups[owner]].append(dependency_id)
        elif disposition == "machine-capability":
            groups["machineCapabilities"].append(dependency_id)
        elif disposition == "external-service":
            groups["externalServices"].append(dependency_id)
        elif disposition == "secret":
            groups["secrets"].append(dependency_id)
        elif disposition in {"stale", "duplicate", "invalid", "exempt"}:
            exclusions.append(
                {
                    "id": dependency_id,
                    "disposition": disposition,
                    "rationale": classification["rationale"],
                }
            )
            if disposition in {"stale", "duplicate", "invalid"}:
                groups["removals"].append(dependency_id)
    for values in groups.values():
        values.sort()
    exclusions.sort(key=lambda item: item["id"])
    unresolved.sort(key=lambda item: item["id"])
    proposed = {"profiles": profiles, **groups}
    return proposed, exclusions, unresolved


def inspect_repository(root: Path, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    root = root.resolve()
    if not root.is_dir():
        raise ValueError(f"repository root is not a directory: {root}")
    file_paths = _visible_files(root)
    files = {_relative(root, path) for path in file_paths}
    detected_dependencies = _detect_dependencies(root, file_paths)
    declared_dependencies = _declared_dependencies(previous)
    detected_ids = {item["id"] for item in detected_dependencies}
    duplicate_declared = sorted(
        item["id"] for item in declared_dependencies if item["id"] in detected_ids
    )
    if duplicate_declared:
        raise ValueError(
            "declaredDependencies contains dependencies now detected automatically: "
            + ", ".join(duplicate_declared)
        )
    dependencies = sorted(
        [*detected_dependencies, *declared_dependencies],
        key=lambda item: item["id"],
    )
    dependency_ids = {item["id"] for item in dependencies}
    previous_classifications = [] if previous is None else previous.get("classifications", [])
    classifications = [
        item
        for item in previous_classifications
        if isinstance(item, dict) and item.get("id") in dependency_ids
    ]
    for classification in classifications:
        _validate_classification(classification)
    classifications.sort(key=lambda item: item["id"])
    profiles = _profiles(root, files, dependencies)
    proposed, exclusions, unresolved = _proposed_state(profiles, dependencies, classifications)
    return {
        "contract": CONTRACT,
        "repository": {"name": root.name},
        "current": {
            "manifests": _manifest_paths(files),
            "locks": _lock_paths(files),
            "commands": _commands(root, file_paths),
            "platformConstraints": _platform_constraints(root, files),
            "canonicalSurfaces": _canonical_surfaces(root, files),
            "dependencies": dependencies,
        },
        "declaredDependencies": declared_dependencies,
        "classifications": classifications,
        "proposed": proposed,
        "exclusions": exclusions,
        "unresolved": unresolved,
    }


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _write_json(value: dict[str, Any], output: Path | None) -> None:
    text = json.dumps(value, indent=2, sort_keys=False) + "\n"
    if output is None:
        sys.stdout.write(text)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="repository-environment")
    subparsers = parser.add_subparsers(dest="command", required=True)
    inventory = subparsers.add_parser("inventory", help="inspect a checkout and produce a reviewable dependency inventory")
    inventory.add_argument("--root", type=Path, default=Path("."))
    inventory.add_argument("--previous", type=Path)
    inventory.add_argument("--output", type=Path)
    check = subparsers.add_parser("check", help="reinspect a reviewed inventory and fail while findings remain unresolved")
    check.add_argument("--root", type=Path, default=Path("."))
    check.add_argument("--inventory", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "inventory":
            previous = _load_json(args.previous) if args.previous else None
            inventory = inspect_repository(args.root, previous=previous)
            _write_json(inventory, args.output)
            return 0
        previous = _load_json(args.inventory)
        inventory = inspect_repository(args.root, previous=previous)
        _write_json(inventory, None)
        return 1 if inventory["unresolved"] else 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"repository-environment: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
