"""One build-chain runtime inventory, shared by selection and the action key.

`plan-package-factory.py` decides which cells a changed script can affect.
`tideforge-action-cache.py` decides which scripts make a cell's output
reusable. Two hand-maintained lists drifted: parse-build-order.py and
extract-buildroot-manifest.py were selected as renderer inputs but omitted
from the key, so an edit to either could restore output built by the old
script.

The inventory must describe what the chain actually executes, including the
helpers invoked from its sourced backend modules.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "build_chain_inputs", ROOT / "scripts" / "build_chain_inputs.py"
)
inputs = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(inputs)


def test_inventory_is_one_module_used_by_both_readers():
    planner = (ROOT / "scripts" / "plan-package-factory.py").read_text()
    cache = (ROOT / "scripts" / "tideforge-action-cache.py").read_text()
    assert "build_chain_inputs" in planner
    assert "build_chain_inputs" in cache
    assert "native_renderers = [" not in cache
    assert 'NATIVE_INPUTS = {"scripts/build-chain.sh"' not in planner


@pytest.mark.parametrize(
    "script",
    [
        "scripts/build_chain_inputs.py",
        "scripts/build-chain.sh",
        "scripts/run-package-factory-cell.sh",
        "scripts/parse-build-order.py",
        "scripts/extract-buildroot-manifest.py",
        "scripts/candidate-rpm-repository.py",
        "scripts/alma-rpmbuild-guard.py",
        "scripts/alma-candidate-snapshot.py",
        "scripts/alma-candidate-resume.py",
        "scripts/github_api.py",
        "scripts/import-fedora-distgit.py",
    ],
)
def test_every_inventory_entry_exists(script):
    assert (ROOT / script).is_file()


def test_common_inventory_covers_helpers_invoked_by_the_chain():
    chain = "\n".join(
        (ROOT / path).read_text()
        for path in (
            "scripts/build-chain.sh",
            "scripts/lib/build-chain/repo.sh",
            "scripts/lib/build-chain/podman.sh",
            "scripts/lib/build-chain/mock.sh",
        )
    )
    # Only executable invocations, not comments (repo.sh mentions
    # diff-buildroots.py in a comment).
    executable = "\n".join(
        line for line in chain.splitlines() if not line.lstrip().startswith("#")
    )
    called = set(
        re.findall(
            r"(?:SCRIPT_DIR|REPO_ROOT)(?:\})/([A-Za-z0-9_.-]+\.py)",
            executable,
        )
    )
    # Only the runner's build-chain branch: the Tideforge branch invokes a
    # different set of scripts that is hashed by action_inputs(), not here.
    runner = (ROOT / "scripts" / "run-package-factory-cell.sh").read_text()
    branch = runner.split("if [[ $engine == build-chain ]]; then", 1)[1].split("exit 0", 1)[0]
    branch = "\n".join(
        line for line in branch.splitlines() if not line.lstrip().startswith("#")
    )
    called.update(re.findall(r"scripts/([A-Za-z0-9_.-]+\.py)", branch))
    covered = {
        pathlib.PurePosixPath(path).name
        for path in (
            inputs.COMMON_INPUTS | inputs.ALMA_INPUTS | inputs.DISTGIT_INPUTS
        )
    }
    assert called <= covered, f"executed but not in the shared inventory: {sorted(called - covered)}"


def test_backend_modules_are_discovered_from_disk():
    assert inputs.backend_modules(ROOT) == frozenset(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "scripts" / "lib" / "build-chain").glob("*.sh")
    )


def test_runtime_scope_matches_what_each_target_executes():
    plain = inputs.runtime_inputs(ROOT, target="el10", manifest_text="tiers: []\n")
    assert "scripts/parse-build-order.py" in plain
    assert "scripts/extract-buildroot-manifest.py" in plain
    assert "scripts/candidate-rpm-repository.py" not in plain
    assert "scripts/import-fedora-distgit.py" not in plain

    distgit = inputs.runtime_inputs(ROOT, target="el10", manifest_text="distgit: demo\n")
    assert "scripts/import-fedora-distgit.py" in distgit

    alma = inputs.runtime_inputs(ROOT, target="alma10", manifest_text="tiers: []\n")
    assert inputs.ALMA_INPUTS <= alma


def test_touches_build_chain_keeps_renderer_selection_behavior():
    assert inputs.touches_build_chain({"scripts/build-chain.sh"})
    assert inputs.touches_build_chain({"scripts/parse-build-order.py"})
    assert inputs.touches_build_chain({"scripts/extract-buildroot-manifest.py"})
    assert inputs.touches_build_chain({"scripts/lib/build-chain/repo.sh"})
    assert not inputs.touches_build_chain({"scripts/import-fedora-distgit.py"})
    assert inputs.touches_distgit({"scripts/import-fedora-distgit.py"})