"""Tideforge common (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import re
import yaml
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / "manifests" / "package-factory.yaml"
VALID_BUILD_SYSTEMS = {"meson", "autotools", "cmake", "cargo", "go", "data", "custom", "python"}
NATIVE_ARCH_INPUT_BOUND = 1024 * 1024
NATIVE_ARCH_PATCH_BOUND = 16
DIST_GIT_RAW_REF = re.compile(r"https://src\.fedoraproject\.org/rpms/[^/]+/raw/([^/]+)/f/")
# One upstream version, rendered verbatim as RPM `Version:` and Debian
# upstream_version. A prerelease is written the way both of those already
# sort it below the final release: a `~` before an alphabetic identifier
# (`1.0.0~beta.1 < 1.0.0`). No `-` (RPM/Debian revision separator), `_`
# (invalid in Debian) or `:` (epoch).
RECIPE_VERSION = re.compile(r"[0-9][0-9A-Za-z.+]*(?:~[A-Za-z][0-9A-Za-z.+]*)?")
# A recipe prerelease (`~beta.1`) in Gentoo's own suffix syntax (`_beta1`),
# which PMS already sorts below the release: _alpha < _beta < _pre < _rc < none.
GENTOO_PRERELEASE = re.compile(
    r"(?P<base>[0-9][0-9.]*)~(?P<kind>alpha|beta|pre|rc)\.?(?P<number>[0-9]*)"
)
# SPDX expressions recipes use, as Gentoo license names (::gentoo licenses/).
# Portage checks LICENSE against ACCEPT_LICENSE by these names, so an SPDX id
# it does not know would mask the package; an unmapped one fails the render.
GENTOO_LICENSES = {
    "GPL-2.0-only": "GPL-2",
    "GPL-2.0-or-later": "GPL-2+",
    "GPL-3.0-only": "GPL-3",
    "GPL-3.0-or-later": "GPL-3+",
    "LGPL-2.1-or-later": "LGPL-2.1+",
    "MIT": "MIT",
    "Apache-2.0": "Apache-2.0",
}
# Deb targets that may rebuild an upstream project's own debian/ tree, and the
# suite named in the downstream changelog entry. Narrow on purpose: add a
# target only with a measured build on it (tunaOS#5433 adds them base by base).
UPSTREAM_PACKAGING_SUITES = {"ubuntu": "resolute"}
# The downstream Debian version for each source format upstream may use. A
# quilt source needs a Debian revision; a native one must not have one.
UPSTREAM_PACKAGING_FORMATS = {
    "3.0 (native)": "{version}+{release}",
    "3.0 (quilt)": "{version}-0{release}",
    # No debian/source/format file: dpkg's default, native for a version
    # without a revision (elementary's stylesheet packaging).
    "1.0": "{version}+{release}",
}
GITHUB_ARCHIVE = re.compile(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/archive/(.+)")
GENTOO_REPO_NAME = "tunaos"
# Directories Portage compresses at install time (FEATURES=docompress). A path
# a recipe lists under files.common must stay at that exact path, as on every
# other format, so the ones under these get `docompress -x`.
GENTOO_DOCOMPRESS_DIRS = ("usr/share/doc/", "usr/share/man/", "usr/share/info/")

__all__ = [
    "ROOT",
    "TARGETS",
    "VALID_BUILD_SYSTEMS",
    "NATIVE_ARCH_INPUT_BOUND",
    "NATIVE_ARCH_PATCH_BOUND",
    "DIST_GIT_RAW_REF",
    "RECIPE_VERSION",
    "GENTOO_PRERELEASE",
    "GENTOO_LICENSES",
    "UPSTREAM_PACKAGING_SUITES",
    "UPSTREAM_PACKAGING_FORMATS",
    "GITHUB_ARCHIVE",
    "GENTOO_REPO_NAME",
    "GENTOO_DOCOMPRESS_DIRS",
    "fail",
    "pacman_version",
    "gentoo_version",
    "gentoo_pf",
    "gentoo_category",
    "gentoo_distfile",
    "rust_version",
    "load_yaml",
    "load_targets",
    "load_dependency_catalog",
    "source_filename",
]

def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr)
    raise SystemExit(1)


def pacman_version(version: str) -> str:
    """The Arch `pkgver` for a recipe version.

    pkgver may not contain `~`, and libalpm has no tilde rule anyway; it
    already sorts a trailing alphabetic segment older than nothing
    (`1.0.0beta.1 < 1.0.0`). Dropping the `~` keeps the same order, which is
    why RECIPE_VERSION requires a letter after it (`1.0~1` would become
    `1.01`, newer than `1.0`).
    """
    return str(version).replace("~", "")


def gentoo_version(version: str) -> str:
    """The ebuild PV for a recipe version (`1.0.0~beta.1` -> `1.0.0_beta1`).

    PMS allows digits and dots plus a fixed set of suffixes; anything else in
    a recipe version has no faithful Gentoo spelling, so it fails rather than
    being bent into one that sorts differently.
    """
    version = str(version)
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
        return version
    match = GENTOO_PRERELEASE.fullmatch(version)
    if not match or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", match["base"]):
        fail(f"version {version!r} has no Gentoo PV spelling "
             "(digits and dots, optionally ~alpha|beta|pre|rc[.]N)")
    return f"{match['base']}_{match['kind']}{match['number']}"


def gentoo_pf(recipe: dict) -> str:
    """`${PF}`: the PV plus `-rN` for a recipe release above 1."""
    release = int(recipe.get("release", 1))
    suffix = f"-r{release - 1}" if release > 1 else ""
    return f"{recipe['name']}-{gentoo_version(recipe['version'])}{suffix}"


def gentoo_category(recipe: dict) -> str:
    category = recipe.get("outputs", {}).get("gpkg", {}).get("category")
    if not isinstance(category, str) or not re.fullmatch(r"[a-z0-9]+-[a-z0-9]+", category):
        fail("outputs.gpkg.category must name a Gentoo category such as gui-wm")
    return category


def gentoo_distfile(recipe: dict, source: dict, index: int) -> str:
    """A source's DISTDIR name: `${P}-<fetched filename>`.

    DISTDIR is shared by every package and version on a host, and Manifest
    pins one checksum per name, so an unversioned asset name
    (tuna-desktop-vendor.tar.gz) must not be reused by the next release.
    """
    return f"{recipe['name']}-{gentoo_version(recipe['version'])}-{source_filename(source, index)}"


def rust_version(recipe: dict) -> str:
    """`build.rust_version`: the toolchain floor a recipe asserts.

    The other formats carry the floor in their native relations
    (`rust >= 1.92`, `rustc (>= 1.92)`); cargo.eclass takes it as RUST_MIN_VER
    instead, which also picks the Rust slot the build runs with.
    """
    value = recipe.get("build", {}).get("rust_version", "")
    if not isinstance(value, str):
        fail("build.rust_version must be a version such as 1.92")
    if value and not re.fullmatch(r"[0-9]+\.[0-9]+(?:\.[0-9]+)?", value):
        fail("build.rust_version must be a version such as 1.92")
    return value


def load_yaml(path: Path) -> dict:
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        fail(f"{path}: expected a mapping")
    return data


def load_targets() -> dict:
    return load_yaml(TARGETS)["targets"]


def load_dependency_catalog() -> dict:
    return load_yaml(TARGETS).get("dependency_catalog", {})


def source_filename(source: dict, index: int) -> str:
    filename = source.get("filename")
    if filename is None:
        filename = Path(source["url"].split("?", 1)[0]).name
    if not isinstance(filename, str) or not filename or Path(filename).name != filename:
        fail("source.filename must be a plain filename")
    return filename
