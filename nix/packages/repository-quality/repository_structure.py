#!/usr/bin/env python3
"""Validate semantic repository structure from repository-development.json."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any


CONFORMANCE_CONTRACT = "idleforge.repository-structure-conformance/v1"

CANONICAL_SLOTS = {
    "src": "single implementation unit",
    "apps": "independently runnable or deployable artifacts",
    "packages": "reusable implementation units",
    "config": "target-agnostic static configuration",
    "docs": "repository documentation",
    "scripts": "repository workflow scripts",
    "tests": "repository tests",
    "schemas": "repository-owned schemas",
    "examples": "examples and contract fixtures",
    "fixtures": "test or validation fixtures",
    "archive": "deliberately retained historical material",
    "nix/packages": "Nix package derivations and build implementation",
    "nix/checks": "Nix check and validation implementation",
    "nix/modules": "reusable target-agnostic Nix modules",
}

RESERVED_METADATA_ROOTS = {
    ".beads": "repository issue/work metadata",
    ".github": "GitHub repository metadata",
    ".idleforge": "IdleForge repository participation metadata",
}

IMPLEMENTATION_SLOT_ROOTS = {"src", "apps", "packages", "config", "nix"}
NON_IMPLEMENTATION_ROOTS = {
    ".beads",
    ".github",
    ".idleforge",
    "docs",
    "scripts",
    "tests",
    "schemas",
    "examples",
    "fixtures",
    "archive",
}
IMPLEMENTATION_EXTENSION_CLASSES = {
    "ecosystem-source",
    "owner-source",
    "harness-source",
    "generated-projection",
}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except ValueError as exc:
        raise ValueError(f"invalid JSON in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _source_paths(root: Path, generated_roots: set[str]) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=False,
        capture_output=True,
    )
    if result.returncode == 0:
        paths: list[str] = []
        for raw in result.stdout.split(b"\0"):
            if not raw:
                continue
            path = raw.decode(errors="surrogateescape")
            candidate = root / path
            if candidate.is_file() or candidate.is_symlink():
                paths.append(path)
        return sorted(set(paths))

    # Nix checks evaluate a Git-filtered source tree without its .git directory.
    # In that case every file in the source closure is repository-owned input.
    paths: list[str] = []
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if ".git" in relative.parts or not (path.is_file() or path.is_symlink()):
            continue
        relative_path = relative.as_posix()
        if any(_path_has_prefix(relative_path, generated_root) for generated_root in generated_roots):
            continue
        paths.append(relative_path)
    return sorted(paths)


def _path_has_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def _selector_ids(path: Path, *, hosts: bool) -> list[str]:
    payload = _json(path)
    result: set[str] = set()

    def add(token: object, field: str) -> None:
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", token):
            raise ValueError(f"invalid selector identity in {path}: {field}: {token!r}")
        if token in result:
            raise ValueError(f"duplicate selector identity in {path}: {token!r}")
        result.add(token)

    def add_map(value: object, field: str) -> None:
        if not isinstance(value, dict) or not value:
            raise ValueError(f"expected nonempty identity map in {path}: {field}")
        for token, record in value.items():
            if not isinstance(record, dict):
                raise ValueError(f"expected identity object in {path}: {field}.{token}")
            add(token, field)

    if hosts:
        if payload.get("contract") != "fleet.hosts/v1":
            raise ValueError(f"expected fleet.hosts/v1 selector input: {path}")
        add_map(payload.get("hosts"), "hosts")
        platforms = payload.get("platform_identities", {})
        if not isinstance(platforms, dict):
            raise ValueError(f"expected platform_identities object in {path}")
        for platform, group in platforms.items():
            field = f"platform_identities.{platform}.identities"
            identities = group.get("identities") if isinstance(group, dict) else None
            if isinstance(identities, list) and identities:
                for token in identities:
                    add(token, field)
            else:
                add_map(identities, field)
    else:
        machines = payload.get("machines")
        if isinstance(machines, list) and machines:
            for machine in machines:
                add(machine.get("id") if isinstance(machine, dict) else None, "machines")
        else:
            add_map(machines, "machines")
    return sorted(result)


def _text(path: Path) -> str | None:
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="ignore")


def _token_present(text: str, token: str) -> bool:
    pattern = rf"(?<![A-Za-z0-9._-]){re.escape(token)}(?![A-Za-z0-9._-])"
    return re.search(pattern, text) is not None


def _is_path_scoped_machine_identity(path: str, machine_id: str, platform_root: str | None) -> bool:
    if not platform_root or not _path_has_prefix(path, platform_root):
        return False
    return machine_id in Path(path).parts[1:-1]


def _is_test_or_fixture_path(path: str) -> bool:
    candidate = Path(path)
    parts = candidate.parts[:-1]
    if any(part in {"test", "tests", "fixture", "fixtures"} for part in parts):
        return True
    name = candidate.name
    return (
        (name.startswith("test_") and name.endswith(".py"))
        or name.endswith("_test.py")
        or name.endswith("_test.go")
        or any(
            name.endswith(suffix)
            for suffix in (
                ".test.js",
                ".test.jsx",
                ".test.ts",
                ".test.tsx",
                ".spec.js",
                ".spec.jsx",
                ".spec.ts",
                ".spec.tsx",
            )
        )
    )


def evaluate(
    root: Path,
    contract_path: Path,
    *,
    fleet_inventory: Path | None = None,
    fleet_hosts: Path | None = None,
) -> dict[str, Any]:
    contract = _json(contract_path)
    structure = contract.get("structure")
    if not isinstance(structure, dict):
        raise ValueError(f"repository development contract has no structure object: {contract_path}")

    slots = [str(value) for value in structure.get("slots", [])]
    raw_required_slots = structure.get("requiredSlots")
    required_slots = (
        slots
        if raw_required_slots is None
        else [str(value) for value in raw_required_slots]
    )
    extensions = [value for value in structure.get("extensions", []) if isinstance(value, dict)]
    generated_roots = {str(value) for value in structure.get("generatedRoots", [])}
    ownership = structure.get("ownership", {})
    topology = ownership.get("infrastructureTopology") if isinstance(ownership, dict) else None
    tracked = _source_paths(root, generated_roots)

    errors: list[str] = []
    extension_map: dict[str, dict[str, Any]] = {}
    pattern_extensions: list[tuple[str, re.Pattern[str], dict[str, Any]]] = []
    seen_patterns: set[str] = set()
    for extension in extensions:
        path = str(extension.get("path", ""))
        root_pattern = str(extension.get("rootPattern", ""))
        if bool(path) == bool(root_pattern):
            errors.append("structure extension must declare exactly one of path or rootPattern")
            continue
        if path:
            if path in extension_map:
                errors.append(f"duplicate extension root: {path}")
            extension_map[path] = extension
            continue
        if root_pattern in seen_patterns:
            errors.append(f"duplicate extension root pattern: {root_pattern}")
            continue
        seen_patterns.add(root_pattern)
        try:
            compiled = re.compile(root_pattern)
        except re.error as exc:
            errors.append(f"invalid extension root pattern {root_pattern!r}: {exc}")
            continue
        pattern_extensions.append((root_pattern, compiled, extension))

    slot_roots = {slot.split("/", 1)[0] for slot in slots}
    ownership_roots: dict[str, str] = {}
    inventory_root = topology_root = platform_root = None
    if isinstance(topology, dict):
        if "inventoryRoot" in topology:
            if topology["inventoryRoot"] != "inventory":
                raise ValueError("infrastructureTopology inventoryRoot must be inventory when declared")
            inventory_root = "inventory"
        if topology.get("topologyRoot") != "topology" or topology.get("platformRoot") != "infra":
            raise ValueError("infrastructureTopology requires topologyRoot=topology and platformRoot=infra")
        topology_root = "topology"
        platform_root = "infra"
        ownership_roots = {
            topology_root: "infrastructure-topology",
            platform_root: "platform-implementation",
        }
        if inventory_root is not None:
            ownership_roots[inventory_root] = "infrastructure-inventory"

    reserved = set(RESERVED_METADATA_ROOTS)
    declared_root_names = slot_roots | set(extension_map) | set(ownership_roots) | generated_roots
    matched_pattern_roots: dict[str, set[str]] = {pattern: set() for pattern, _, _ in pattern_extensions}
    for required_slot in required_slots:
        if required_slot not in slots:
            errors.append(f"required canonical slot is not declared as allowed: {required_slot}")
    for extension_root in sorted(extension_map):
        if extension_root in reserved or extension_root in slot_roots or extension_root in ownership_roots:
            errors.append(f"extension root collides with a canonical ownership boundary: {extension_root}")
    for generated_root in sorted(generated_roots):
        if generated_root in reserved or generated_root in slot_roots or generated_root in extension_map or generated_root in ownership_roots:
            errors.append(f"generated root collides with a source ownership boundary: {generated_root}")

    counts: Counter[tuple[str, str]] = Counter()
    for path in tracked:
        if "/" not in path:
            continue
        root_name = path.split("/", 1)[0]
        if root_name in generated_roots:
            counts[(root_name, "generated-root")] += 1
            errors.append(f"generated root contains tracked source: {path}")
            continue
        if root_name in RESERVED_METADATA_ROOTS:
            counts[(root_name, "repository-metadata")] += 1
            continue
        if root_name == "nix":
            parts = path.split("/")
            if len(parts) < 3:
                counts[(path, "unknown-nix-root")] += 1
                errors.append(f"Nix implementation must live under nix/packages, nix/checks, or nix/modules: {path}")
                continue
            nix_root = "/".join(parts[:2])
            if nix_root not in slots or nix_root not in {"nix/packages", "nix/checks", "nix/modules"}:
                counts[(nix_root, "unknown-nix-root")] += 1
                errors.append(f"undeclared or unsupported Nix implementation root: {nix_root}")
            else:
                counts[(nix_root, "canonical-slot")] += 1
            continue
        if root_name in slots:
            counts[(root_name, "canonical-slot")] += 1
            continue
        if root_name in extension_map:
            counts[(root_name, f"extension:{extension_map[root_name].get('semanticClass', 'unknown')}")] += 1
            continue
        if root_name in ownership_roots:
            counts[(root_name, ownership_roots[root_name])] += 1
            continue
        pattern_matches = [
            (pattern, extension)
            for pattern, compiled, extension in pattern_extensions
            if compiled.fullmatch(root_name)
        ]
        if len(pattern_matches) == 1:
            pattern, extension = pattern_matches[0]
            matched_pattern_roots[pattern].add(root_name)
            counts[
                (root_name, f"extension-pattern:{extension.get('semanticClass', 'unknown')}")
            ] += 1
            continue
        if len(pattern_matches) > 1:
            patterns = ", ".join(sorted(pattern for pattern, _ in pattern_matches))
            counts[(root_name, "ambiguous-extension-pattern")] += 1
            errors.append(f"tracked root matches multiple extension patterns: {root_name}: {patterns}")
            continue
        counts[(root_name, "unknown-root")] += 1
        errors.append(f"tracked root is not declared by the structure contract: {root_name}")

    for slot in required_slots:
        if not any(_path_has_prefix(path, slot) for path in tracked):
            errors.append(f"declared canonical slot has no tracked content: {slot}")
    for extension_root in extension_map:
        if not any(_path_has_prefix(path, extension_root) for path in tracked):
            errors.append(f"declared extension root has no tracked content: {extension_root}")
    for root_pattern, _, _ in pattern_extensions:
        if not matched_pattern_roots[root_pattern]:
            errors.append(f"declared extension root pattern has no tracked content: {root_pattern}")
    for ownership_root in ownership_roots:
        if ownership_root and not any(_path_has_prefix(path, ownership_root) for path in tracked):
            errors.append(f"declared infrastructure ownership root has no tracked content: {ownership_root}")

    structure_class = str(structure.get("class", ""))
    if structure_class == "ecosystem-native" and not any(
        extension.get("semanticClass") == "ecosystem-source" for extension in extensions
    ):
        errors.append("ecosystem-native structure requires an ecosystem-source extension")
    if structure_class == "research" and extensions and not any(
        extension.get("semanticClass") == "research-evidence" for extension in extensions
    ):
        errors.append("research extensions must include a research-evidence root")

    if fleet_inventory is not None and fleet_hosts is not None:
        raise ValueError("choose exactly one of --fleet-inventory or --fleet-hosts")
    if structure_class == "infrastructure-control-plane" and not isinstance(topology, dict):
        errors.append("infrastructure-control-plane requires infrastructureTopology ownership")
    selector_input = fleet_inventory if inventory_root is not None else fleet_hosts
    if isinstance(topology, dict):
        if inventory_root is not None and fleet_hosts is not None:
            raise ValueError("split infrastructureTopology requires --fleet-inventory, not --fleet-hosts")
        if inventory_root is None and fleet_inventory is not None:
            raise ValueError("unified infrastructureTopology requires --fleet-hosts, not --fleet-inventory")
        if selector_input is None:
            flag = "--fleet-inventory" if inventory_root is not None else "--fleet-hosts"
            errors.append(f"infrastructureTopology requires explicit selector input: {flag}")

    if fleet_inventory is not None or fleet_hosts is not None:
        if not isinstance(topology, dict):
            errors.append("Fleet machine selector checking requires infrastructureTopology ownership")
        else:
            assert selector_input is not None
            machine_ids = _selector_ids(selector_input, hosts=inventory_root is None)
            selector_exemptions: dict[tuple[str, str], str] = {}
            raw_selector_exemptions = topology.get("machineSelectorExemptions", [])
            if not isinstance(raw_selector_exemptions, list):
                errors.append("infrastructureTopology machineSelectorExemptions must be a list")
                raw_selector_exemptions = []
            for exemption in raw_selector_exemptions:
                if not isinstance(exemption, dict):
                    errors.append("Fleet machine selector exemption must be an object")
                    continue
                token = exemption.get("token")
                path = exemption.get("path")
                reason = exemption.get("reason")
                if not all(isinstance(value, str) and value for value in (token, path, reason)):
                    errors.append("Fleet machine selector exemption requires token, path, and reason")
                    continue
                if token not in machine_ids:
                    errors.append(f"Fleet machine selector exemption references unknown machine token: {token}")
                    continue
                if path not in tracked:
                    errors.append(f"Fleet machine selector exemption references untracked path: {path}")
                    continue
                key = (path, token)
                if key in selector_exemptions:
                    errors.append(f"duplicate Fleet machine selector exemption for {token!r}: {path}")
                    continue
                selector_exemptions[key] = reason
            used_selector_exemptions: set[tuple[str, str]] = set()
            implementation_extensions = {
                root_name
                for root_name, extension in extension_map.items()
                if extension.get("semanticClass") in IMPLEMENTATION_EXTENSION_CLASSES
            }
            implementation_patterns = [
                compiled
                for _, compiled, extension in pattern_extensions
                if extension.get("semanticClass") in IMPLEMENTATION_EXTENSION_CLASSES
            ]
            implementation_roots = IMPLEMENTATION_SLOT_ROOTS | implementation_extensions
            if platform_root:
                implementation_roots.add(platform_root)
            allowed_selector_roots = {value for value in (inventory_root, topology_root) if value}
            for path in tracked:
                if "/" not in path:
                    continue
                if _is_test_or_fixture_path(path):
                    continue
                root_name = path.split("/", 1)[0]
                if root_name in allowed_selector_roots or root_name in NON_IMPLEMENTATION_ROOTS:
                    continue
                if root_name not in implementation_roots and not any(
                    pattern.fullmatch(root_name) for pattern in implementation_patterns
                ):
                    continue
                body = _text(root / path)
                if body is None:
                    continue
                for machine_id in machine_ids:
                    if _token_present(body, machine_id):
                        if _is_path_scoped_machine_identity(path, machine_id, platform_root):
                            continue
                        exemption_key = (path, machine_id)
                        if exemption_key in selector_exemptions:
                            used_selector_exemptions.add(exemption_key)
                            continue
                        errors.append(
                            f"concrete Fleet machine selector {machine_id!r} appears outside inventory/topology: {path}"
                        )
            for path, token in sorted(set(selector_exemptions) - used_selector_exemptions):
                errors.append(f"unused Fleet machine selector exemption for {token!r}: {path}")

    roots = [
        {"path": path, "classification": classification, "trackedFiles": count}
        for (path, classification), count in sorted(counts.items())
    ]
    return {
        "contract": CONFORMANCE_CONTRACT,
        "repository": str(root.resolve()),
        "structureClass": structure_class,
        "declaredRoots": sorted(declared_root_names),
        "requiredRoots": sorted(required_slots),
        "declaredRootPatterns": sorted(pattern for pattern, _, _ in pattern_extensions),
        "roots": roots,
        "errors": sorted(set(errors)),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "classify"])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--contract", type=Path, default=Path("repository-development.json"))
    selectors = parser.add_mutually_exclusive_group()
    selectors.add_argument("--fleet-inventory", type=Path)
    selectors.add_argument("--fleet-hosts", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    contract_path = args.contract
    if not contract_path.is_absolute():
        contract_path = root / contract_path
    fleet_inventory = args.fleet_inventory
    if fleet_inventory is not None and not fleet_inventory.is_absolute():
        fleet_inventory = root / fleet_inventory
    fleet_hosts = args.fleet_hosts
    if fleet_hosts is not None and not fleet_hosts.is_absolute():
        fleet_hosts = root / fleet_hosts

    try:
        result = evaluate(root, contract_path, fleet_inventory=fleet_inventory, fleet_hosts=fleet_hosts)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.command == "classify" or args.json:
        json.dump(result, sys.stdout, indent=2)
        sys.stdout.write("\n")
    elif result["errors"]:
        for error in result["errors"]:
            print(f"ERROR: {error}", file=sys.stderr)
    else:
        print("repository structure conformance passed")
    return 1 if result["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
