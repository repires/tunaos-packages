"""Tideforge recipe (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    fail,
    load_dependency_catalog,
    source_filename
)

__all__ = ['resolve_capabilities', 'implied_capabilities', 'deduplicate', 'target_dependencies', 'target_runtime_dependencies', 'provides_entries', 'source_entries', 'rpm_source_field']


def resolve_capabilities(capabilities: list[str], target: str) -> list[str]:
    catalog = load_dependency_catalog()
    packages: list[str] = []
    for capability in capabilities:
        if capability not in catalog:
            fail(f"unknown dependency capability: {capability}")
        target_packages = catalog[capability].get(target)
        if not isinstance(target_packages, list) or not target_packages:
            fail(f"dependency capability {capability} has no mapping for {target}")
        packages.extend(target_packages)
    return packages


def implied_capabilities(recipe: dict) -> list[str]:
    """Capabilities a recipe's build settings require without naming them.

    `build.cmake_generator: Ninja` makes ninja a build-time requirement on
    every target, but nothing made that automatic: each target list had to
    remember it by hand, and openSUSE's did not (#478). Its cells installed
    no ninja, configured a Ninja tree anyway, and died in %cmake_build.
    Deriving the dependency from the setting that causes it stops the two
    drifting apart again -- and the catalog supplies the per-distro spelling
    (`ninja-build` on EL and Debian, `ninja` on openSUSE and Arch), which is
    the other half of what each list had to get right by hand.
    """
    if recipe.get("build_system") != "cmake":
        return []
    return ["ninja"] if recipe.get("build", {}).get("cmake_generator") == "Ninja" else []


def deduplicate(names: list[str]) -> list[str]:
    """Drop repeats, keeping first occurrence.

    An implied capability can name a package a target list already carries
    explicitly. Emitting it twice is harmless to every package manager here
    but noisy in the rendered spec/control/PKGBUILD, and a duplicated
    Build-Depends reads like a mistake to anyone auditing one.
    """
    seen: set[str] = set()
    return [name for name in names if not (name in seen or seen.add(name))]


def target_dependencies(recipe: dict, target: str) -> list[str]:
    build = recipe.get("dependencies", {}).get("build", {})
    capabilities = list(build.get("capabilities", [])) + implied_capabilities(recipe)
    return deduplicate(
        list(build.get("common", []))
        + resolve_capabilities(capabilities, target)
        + list(build.get("targets", {}).get(target, []))
    )


def target_runtime_dependencies(recipe: dict, target: str) -> list[str]:
    runtime = recipe.get("dependencies", {}).get("runtime", {})
    return (
        list(runtime.get("common", []))
        + resolve_capabilities(list(runtime.get("capabilities", [])), target)
        + list(runtime.get("targets", {}).get(target, []))
    )


def provides_entries(recipe: dict) -> list[str]:
    """Names this recipe's artifact also provides.

    A recipe may declare `provides:` to alias an upstream name that runtime
    Requires are written against -- cosmic-icon-theme provides `cosmic-icons`
    (#169). Rendered into the RPM spec, the deb control file, and the Arch
    PKGBUILD so the alias holds on every format.
    """
    provides = recipe.get("provides") or []
    if isinstance(provides, str):
        provides = [provides]
    return [str(item) for item in provides]


def source_entries(recipe: dict, target: str | None = None) -> list[dict]:
    """Return the primary source followed by pinned auxiliary source trees.

    ``source`` remains the build root for compatibility.  ``sources`` is for
    source closures such as upstream git submodules: every entry is an archive
    with a checksum and an explicit destination below that build root.  An
    entry with ``targets`` belongs to those targets' builds only; a renderer
    passes its target to drop it everywhere else.  Without a target (fetch,
    verification) every entry is returned.
    """
    entries = [dict(recipe["source"])]
    extras = recipe.get("sources", [])
    if not isinstance(extras, list):
        fail("sources must be a list")
    entries.extend(
        dict(item) if isinstance(item, dict) else item
        for item in extras
        if target is None
        or not isinstance(item, dict)
        or "targets" not in item
        or target in item["targets"]
    )
    return entries


def rpm_source_field(source: dict, index: int) -> str:
    # rpmbuild ignores the dist-git `name::url` rename convention: it always
    # resolves a source to its URL basename, both for %{SOURCEn} in %prep and
    # for the SOURCES files it packs into the SRPM. The fetch script writes each
    # source under its `filename:` override, so a source whose override differs
    # from the URL basename is unreachable. Keep the provenance URL only when
    # its basename already matches the fetched filename; otherwise reference the
    # local filename directly so rpm can find it on disk.
    filename = source_filename(source, index)
    url = source["url"]
    if Path(url.split("?", 1)[0]).name == filename:
        return f"{filename}::{url}"
    return filename
