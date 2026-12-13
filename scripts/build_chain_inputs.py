#!/usr/bin/env python3
"""The scripts a native build-chain cell executes, in one inventory.

Two readers need this set. ``plan-package-factory.py`` uses it to select the
cells a change can affect, and ``tideforge-action-cache.py`` hashes it into the
cell's action key. Before this module each carried its own hand-written list.
The action key list omitted ``parse-build-order.py`` and
``extract-buildroot-manifest.py``, so editing either could leave a cell
reusing output produced by the older script.

The scopes mirror actual execution:

* common inputs run for every build-chain cell;
* dist-git inputs run only when the cell's build order declares ``distgit:``;
* Alma inputs run only for the signed-candidate targets.

Backend modules are discovered from ``scripts/lib/build-chain/`` because
``build-chain.sh`` sources every ``*.sh`` file there.
"""
from __future__ import annotations

import pathlib
import re

ALMA_TARGETS = frozenset({"alma10", "alma10-kitten"})

# run-package-factory-cell.sh is the cell boundary that invokes
# build-chain.sh; the other common files are invoked by the chain itself.
COMMON_INPUTS = frozenset({
    "scripts/build_chain_inputs.py",
    "scripts/run-package-factory-cell.sh",
    "scripts/build-chain.sh",
    "scripts/parse-build-order.py",
    "scripts/extract-buildroot-manifest.py",
})

ALMA_INPUTS = frozenset({
    "scripts/candidate-rpm-repository.py",
    "scripts/alma-rpmbuild-guard.py",
    "scripts/alma-candidate-snapshot.py",
    "scripts/alma-candidate-resume.py",
    "scripts/github_api.py",
})

DISTGIT_INPUTS = frozenset({
    "scripts/import-fedora-distgit.py",
})

BACKEND_MODULE = re.compile(r"^scripts/lib/build-chain/[^/]+\.sh$")


def backend_modules(root: pathlib.Path) -> frozenset[str]:
    """Every shell module build-chain.sh sources, repository-relative."""
    directory = root / "scripts" / "lib" / "build-chain"
    return frozenset(
        path.relative_to(root).as_posix()
        for path in sorted(directory.glob("*.sh"))
    )


def runtime_inputs(
    root: pathlib.Path, *, target: str, manifest_text: str
) -> frozenset[str]:
    """The exact scripts one build-chain cell runs, repository-relative.

    ``manifest_text`` is the cell's build-order manifest. The dist-git
    importer runs only when that manifest declares a ``distgit:`` package,
    and the signed-candidate helpers run only for Alma targets.
    """
    inputs = set(COMMON_INPUTS) | set(backend_modules(root))
    if target in ALMA_TARGETS:
        inputs.update(ALMA_INPUTS)
    if "distgit:" in manifest_text:
        inputs.update(DISTGIT_INPUTS)
    return frozenset(inputs)


def touches_build_chain(changed: set[str]) -> bool:
    """True when a change can alter every build-chain cell.

    Alma helper edits are included conservatively so the planner keeps the
    same cross-family coverage it has today; the action key remains scoped
    to the targets that execute those helpers.
    """
    return bool(changed & (COMMON_INPUTS | ALMA_INPUTS)) or any(
        BACKEND_MODULE.match(path) for path in changed
    )


def touches_distgit(changed: set[str]) -> bool:
    return bool(changed & DISTGIT_INPUTS)