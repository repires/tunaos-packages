#!/usr/bin/env python3
"""Validate the package-factory contract and its data-driven matrix coverage."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import yaml

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import factory_contract  # noqa: E402


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def load_mapping(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        fail(f"{path}: expected a YAML mapping")
    return data


def gate_targets(workflows: list[Path]) -> set[str]:
    """Compatibility helper for tests and downstream callers of the old API."""
    exercised: set[str] = set()
    for workflow in workflows:
        if not workflow.exists():
            continue
        text = workflow.read_text(encoding="utf-8")
        for match in re.finditer(r"--target\s+\"?([a-z0-9-]+)\b", text):
            exercised.add(match.group(1))
        for match in re.finditer(r"^\s*target:\s*([a-z0-9-]+)\s*$", text, re.MULTILINE):
            exercised.add(match.group(1))
        for match in re.finditer(r"^\s*target:\s*\[([^\]]+)\]\s*$", text, re.MULTILINE):
            for name in match.group(1).split(","):
                name = name.strip().strip("\"'")
                if re.fullmatch(r"[a-z0-9-]+", name):
                    exercised.add(name)
    return exercised


def check_gate_coverage(targets: set[str], workflows: list[Path]) -> None:
    check_coverage(targets, gate_targets(workflows))


def matrix_targets(root: Path) -> set[str]:
    """Discover target coverage from recipe and native-build data, not workflow YAML."""
    exercised: set[str] = set()
    for recipe_path in sorted((root / "packages").glob("*/package.yaml")):
        recipe = load_mapping(recipe_path)
        declared = recipe.get("targets") or []
        if not isinstance(declared, list):
            fail(f"{recipe_path}: targets must be a list")
        exercised.update(str(target) for target in declared)
    registry_path = root / "manifests" / "package-builds.yaml"
    if registry_path.exists():
        registry = load_mapping(registry_path)
        for build in registry.get("native_builds") or []:
            if not isinstance(build, dict) or not build.get("target"):
                fail(f"{registry_path}: every native build requires a target")
            exercised.add(str(build["target"]))
    return exercised


def check_coverage(targets: set[str], exercised: set[str]) -> None:
    unknown = sorted(exercised - targets)
    if unknown:
        fail(f"matrix data references undeclared target(s): {unknown}")
    uncovered = sorted(targets - exercised)
    if uncovered:
        fail(f"declared target(s) with zero matrix cells: {uncovered}")
    print(f"Matrix coverage: all {len(targets)} declared targets are exercised")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--gate-workflow", type=Path, action="append", default=None)
    args = parser.parse_args()
    try:
        contract = factory_contract.load_contract(
            args.manifest, require_schema=True, strict=True
        )
    except factory_contract.ContractError as error:
        fail(str(error))

    print("Package factory manifest: valid")
    root = args.manifest.parent.parent
    if args.gate_workflow:
        check_gate_coverage(set(contract.targets), args.gate_workflow)
    else:
        check_coverage(set(contract.targets), matrix_targets(root))


if __name__ == "__main__":
    main()
