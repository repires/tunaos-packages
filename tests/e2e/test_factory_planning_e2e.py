"""End-to-end tests for factory contract validation, planning, and publish resolution."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _run_script(script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / script_name), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_contract_validation_and_gate_coverage_e2e() -> None:
    """Validate factory contracts, target coverage, and structure end-to-end."""
    validate = _run_script(
        "validate-package-factory.py",
        "manifests/package-factory.yaml",
    )
    assert validate.returncode == 0, validate.stderr
    assert "Package factory manifest: valid" in validate.stdout
    assert "Matrix coverage:" in validate.stdout

    gate = _run_script("check-gate-coverage.py")
    assert gate.returncode == 0, gate.stderr
    assert "0 uncovered" in gate.stdout

    structure = _run_script("factory-status.py", "--check-structure")
    assert structure.returncode == 0, structure.stderr
    assert "structure ok:" in structure.stdout


def test_planner_build_chain_matrix_and_publish_resolution_e2e(tmp_path: Path) -> None:
    """Plan build-chain cells via CLI, then resolve publish targets from the plan."""
    planned = _run_script(
        "plan-package-factory.py",
        "--selector",
        "engine=build-chain",
    )
    assert planned.returncode == 0, planned.stderr
    payload = json.loads(planned.stdout)
    assert payload["count"] > 0
    assert payload["selection_count"] == payload["count"]
    assert payload["selection_digest"].startswith("sha256:")
    assert len(payload["selection_digest"]) == 71
    assert payload["batch_count"] >= 1
    assert len(payload["matrices"]) == 3

    shard0 = json.loads(payload["matrices"][0])["include"]
    assert shard0
    cell_ids = {cell["id"] for cell in shard0}
    assert "gnome50-el10-x86_64" in cell_ids

    # Full-chain cells emit continuation shards into matrices[1] and matrices[2].
    if len(payload["matrices"]) > 1:
        shard1_ids = {cell["id"] for cell in json.loads(payload["matrices"][1])["include"]}
        assert "gnome50-el10-x86_64-c1" in shard1_ids

    github_output = tmp_path / "github_output.txt"
    publish = _run_script(
        "plan-build-chain-publish.py",
        "--cells",
        "gnome50-el10-x86_64",
        "--github-output",
        str(github_output),
    )
    assert publish.returncode == 0, publish.stderr
    assert "gnome50-el10-x86_64 -> gnome50/10-stream-x86_64" in publish.stdout

    output_lines = github_output.read_text(encoding="utf-8").splitlines()
    matrix_line = next(line for line in output_lines if line.startswith("matrix="))
    resolved = json.loads(matrix_line.split("=", 1)[1])["include"]
    assert len(resolved) == 1
    assert resolved[0]["id"] == "gnome50-el10-x86_64"
    assert resolved[0]["r2_path"] == "gnome50/10-stream-x86_64"


def test_planner_refuses_unknown_publish_cell_and_selects_recipe_changes_e2e(
    tmp_path: Path,
) -> None:
    """Changed-file planning targets affected recipe cells; unknown publish cells fail."""
    changed_file = tmp_path / "changed.txt"
    changed_file.write_text("packages/greetd/package.yaml\n", encoding="utf-8")
    changed = _run_script(
        "plan-package-factory.py",
        "--changed-files",
        str(changed_file),
    )
    assert changed.returncode == 0, changed.stderr
    payload = json.loads(changed.stdout)
    selected = json.loads(payload["matrices"][0])["include"]
    assert selected
    assert {cell["package"] for cell in selected} == {"greetd"}
    assert {"el10", "ubuntu", "debian", "arch"} <= {cell["target"] for cell in selected}

    rejected = _run_script(
        "plan-build-chain-publish.py",
        "--cells",
        "nonexistent-cell",
    )
    assert rejected.returncode == 1
    assert "not a build-chain cell" in rejected.stdout
    assert "1 cell(s) refused" in rejected.stderr


def test_build_order_manifest_validation_and_query_e2e() -> None:
    """Validate and query build-order.yml end-to-end via parse-build-order.py."""
    valid = _run_script("parse-build-order.py", "build-order.yml", "--validate")
    assert valid.returncode == 0, valid.stderr
    assert "Schema valid" in valid.stdout

    tiers = _run_script("parse-build-order.py", "build-order.yml", "--tiers")
    assert tiers.returncode == 0, tiers.stderr
    tier_names = tiers.stdout.splitlines()
    assert "base-tools" in tier_names

    all_packages = _run_script(
        "parse-build-order.py",
        "build-order.yml",
        "--all",
        "--target",
        "alma10",
    )
    assert all_packages.returncode == 0, all_packages.stderr
    lines = all_packages.stdout.splitlines()
    assert lines
    assert all("\t" in line for line in lines)
