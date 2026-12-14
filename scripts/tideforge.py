#!/usr/bin/env python3
"""Tideforge: render one TunaOS recipe into native package metadata.

This deliberately owns the repetitive packaging boilerplate.  Recipes retain
small target-specific dependency overrides, because distro package names and
toolchain availability are real compatibility constraints.

Implementation lives in focused submodules next to this file:

- ``tideforge_common``: constants, version helpers, YAML/target loaders
- ``tideforge_build``: build-system option/command helpers, target recipes
- ``tideforge_recipe``: dependency resolution and source entries
- ``tideforge_validate``: recipe validation and native packaging metadata
- ``tideforge_rpm`` / ``tideforge_deb`` / ``tideforge_arch`` / ``tideforge_gentoo``:
  per-format renderers
- ``tideforge_render``: format dispatch

This module re-exports the full public surface so existing callers keep
importing ``tideforge`` unchanged, and owns the CLI entry point.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import artifact_contract  # noqa: E402,F401
import factory_contract  # noqa: E402,F401

from tideforge_arch import *  # noqa: E402,F403
from tideforge_build import *  # noqa: E402,F403
from tideforge_common import *  # noqa: E402,F403
from tideforge_deb import *  # noqa: E402,F403
from tideforge_gentoo import *  # noqa: E402,F403
from tideforge_recipe import *  # noqa: E402,F403
from tideforge_render import *  # noqa: E402,F403
from tideforge_rpm import *  # noqa: E402,F403
from tideforge_validate import *  # noqa: E402,F403

import tideforge_arch
import tideforge_common
import tideforge_deb
import tideforge_rpm
import tideforge_validate

_validate_impl = validate
_render_impl = render


def _sync_root() -> None:
    # Tests load this module via spec_from_file_location (absent from
    # sys.modules) and monkeypatch tideforge.ROOT. Submodules captured ROOT
    # by value at import, so push the current root-module values into them
    # before delegating. TARGETS is pushed as bound on this module only --
    # deliberately not recomputed from a patched ROOT, matching the original
    # monolith where TARGETS was bound at import.
    for _module in (
        tideforge_common,
        tideforge_validate,
        tideforge_arch,
        tideforge_deb,
        tideforge_rpm,
    ):
        _module.ROOT = ROOT
        if hasattr(_module, "TARGETS"):
            _module.TARGETS = TARGETS


def validate(recipe, target=None) -> None:
    _sync_root()
    _validate_impl(recipe, target)


def render(recipe, target):
    _sync_root()
    return _render_impl(recipe, target)


def main() -> None:
    parser = argparse.ArgumentParser(prog="tideforge")
    commands = parser.add_subparsers(dest="command", required=True)
    validate_parser = commands.add_parser("validate")
    validate_parser.add_argument("recipe", type=Path)
    plan_parser = commands.add_parser("plan")
    plan_parser.add_argument("recipe", type=Path)
    plan_parser.add_argument("--target", required=True)
    render_parser = commands.add_parser("render")
    render_parser.add_argument("recipe", type=Path)
    render_parser.add_argument("--target", required=True)
    render_parser.add_argument("--output", required=True, type=Path)
    # `verify` prints how the recipe proves itself installed, so the gate can
    # read smoke/install_name from the recipe instead of carrying hand-written
    # matrix copies of them (#139: nothing connected the cell to the recipe).
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("recipe", type=Path)
    verify_parser.add_argument("--target", required=True)
    verify_parser.add_argument("--field", required=True, choices=["smoke", "install_name"])
    args = parser.parse_args()
    recipe = load_yaml(args.recipe)
    target = getattr(args, "target", None)
    validate(recipe, target)
    if args.command == "validate":
        print(f"{args.recipe}: valid")
    elif args.command == "plan":
        print(
            json.dumps(
                {
                    "package": recipe["name"],
                    "target": target,
                    "build_dependencies": target_dependencies(recipe, target),
                    "format": load_targets()[target]["format"],
                },
                indent=2,
            )
        )
    elif args.command == "verify":
        value = verify_metadata(recipe, target).get(args.field)
        if not value or not str(value).strip():
            # An empty smoke must be a loud failure, not an empty string a
            # shell would happily exec as a no-op success.
            fail(f"{args.recipe}: no verify.{args.field} for target {target}")
        print(value)
    else:
        for relative_path, content in render(recipe, target).items():
            destination = args.output / relative_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content)
            if destination.name == "rules":
                destination.chmod(0o755)
        print(f"Rendered {recipe['name']} for {target} into {args.output}")


if __name__ == "__main__":
    main()
