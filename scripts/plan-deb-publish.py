#!/usr/bin/env python3
"""Emit the deb publish matrix from the target contract and the recipes.

publish-tideforge-debs.yml was the last publisher with a hand-written
`include:` list. publish-tideforge-rpms.yml resolves its matrix from the
recipes in a plan job and publish-build-chain-rpms.yml calls
plan-build-chain-publish.py; only the deb one asked a human to keep a literal
matrix in step with reality (#479).

That is not a style complaint. A hand-listed matrix cannot report a MISSING
row, because a row that was never written looks exactly like a row nobody
wanted -- which is how every deb ever published turned out to be amd64: the
matrix had no `arch` key at all, and nothing anywhere said it should. The
same list also had to be widened by hand whenever a recipe proved out.

What is derived here rather than typed:

  * the architectures come from the target's `architectures` in
    manifests/package-factory.yaml -- the same list the gate builds, so the
    two cannot drift apart again;
  * the build image comes from the target's `probe_image`, exactly as
    plan-package-factory.py resolves a cell's image;
  * every requested package is checked to EXIST and to declare the target it
    is being published to, so a typo or an untargeted recipe fails at plan
    time instead of part-way through a wave that is already writing to R2.

What is deliberately NOT derived: the package list. Publishing stays an
explicit act with an explicit default wave -- "nothing gets published that a
gate cell has not exercised" is a judgement a human makes, and turning it
into "every recipe that targets deb" would silently widen what ships.

The distro LABELS are also not derived. `ubuntu`, `ubuntu-rolling`,
`debian-sid`, `debian-trixie` and `ubuntu-noble` are R2 prefixes
(r2:bluefin/tideforge/<distro>/, served at repo.tunaos.org/tideforge/<distro>/);
renaming one would orphan a published repository, so the label->target
mapping is explicit and pinned by a test.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import factory_contract  # noqa: E402  (needs the path above)
import publisher_contract  # noqa: E402
import tideforge  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]

# label -> target. The label is the published repository's path segment and
# cannot change without orphaning the repo; the target is what the renderer
# and the contract call the same distribution.
DISTRO_TARGETS = {
    "ubuntu": "ubuntu",
    "ubuntu-rolling": "ubuntu-rolling",
    "debian-sid": "debian",
    "debian-trixie": "trixie",
    "ubuntu-noble": "noble",
}

# Native runners. A cross-built deb is not what these targets install, so
# each arch builds on its own hardware rather than under qemu.
RUNNERS = {
    "amd64": "ubuntu-latest",
    "arm64": "ubuntu-24.04-arm",
}


def fail(message: str) -> None:
    sys.exit(f"plan-deb-publish: {message}")


def split(value: str) -> list[str]:
    return publisher_contract.split(value)


def plan(packages: list[str], distros: list[str], arches: list[str] | None) -> list[dict]:
    if not packages:
        fail("no packages requested")

    unknown = sorted(set(distros) - set(DISTRO_TARGETS))
    if unknown:
        fail(f"unknown distro(s): {unknown}; known: {sorted(DISTRO_TARGETS)}")

    include: list[dict] = []
    for distro in distros:
        target_name = DISTRO_TARGETS[distro]
        target = publisher_contract.target(target_name, "deb", fail)
        image = target.probe_image
        selected = publisher_contract.architectures(target_name, target, arches, RUNNERS, fail)

        for package in packages:
            recipe = publisher_contract.recipe(package, target_name, fail)
            # The binary package verify installs: the recipe's install_name
            # for this target, not always its name (cpptrace-devel ships
            # libcpptrace-dev on deb targets).
            install_name = tideforge.verify_metadata(recipe, target_name)["install_name"]
            for arch in selected:
                include.append({
                    "package": package,
                    "install_name": install_name,
                    "distro": distro,
                    "target": target_name,
                    "image": image,
                    "arch": arch,
                    "runner": RUNNERS[arch],
                    "cell_id": factory_contract.tideforge_cell_id(
                        package, target_name, arch
                    ),
                })

    if not include:
        fail("empty publish matrix")
    return include


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--packages", required=True, help="comma-separated recipe names under packages/"
    )
    parser.add_argument(
        "--distros", default="ubuntu,debian-sid", help="comma-separated distro labels"
    )
    parser.add_argument(
        "--arches",
        default="",
        help="comma-separated arches; default is every arch the target declares",
    )
    parser.add_argument("--github-output", help="append matrix=<json> here")
    args = parser.parse_args()

    include = plan(split(args.packages), split(args.distros), split(args.arches) or None)
    matrix = json.dumps({"include": include})
    distros = sorted({row["distro"] for row in include})
    arches = sorted({row["arch"] for row in include})

    # The publish and verify jobs used to hard-code `distro: [ubuntu,
    # debian-sid]` and `arch: [amd64, arm64]` of their own. That is wrong the
    # moment a wave is narrowed: publishing a distro the build never produced
    # rclone-syncs an EMPTY tree over a live repository -- the #124
    # repo-wipe shape -- and verifying an unpublished arch fails a wave that
    # did exactly what it was asked to. Both now follow what was actually
    # built.
    verify_rows: list[dict] = []
    for row in include:
        verify = next((r for r in verify_rows if (r["distro"], r["arch"]) == (row["distro"], row["arch"])), None)
        if verify is None:
            verify = {
                "distro": row["distro"],
                "arch": row["arch"],
                "image": row["image"],
                "runner": row["runner"],
                "install": "",
            }
            verify_rows.append(verify)
        verify["install"] = " ".join(filter(None, [verify["install"], row["install_name"]]))
    verify_matrix = json.dumps({"include": verify_rows})

    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as handle:
            handle.write(f"matrix={matrix}\n")
            handle.write(f"verify_matrix={verify_matrix}\n")
            handle.write(f"distros={json.dumps(distros)}\n")
            handle.write(f"arches={json.dumps(arches)}\n")
    print(json.dumps({
        "count": len(include),
        "distros": distros,
        "arches": arches,
        "verify_count": len(verify_rows),
        "matrix": json.loads(matrix),
        "verify_matrix": json.loads(verify_matrix),
    }, indent=2))


if __name__ == "__main__":
    main()
