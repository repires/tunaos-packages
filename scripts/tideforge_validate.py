"""Tideforge validate (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import hashlib, re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import artifact_contract
import factory_contract
from tideforge_common import (
    GITHUB_ARCHIVE,
    UPSTREAM_PACKAGING_FORMATS,
    UPSTREAM_PACKAGING_SUITES,
    DIST_GIT_RAW_REF,
    GENTOO_LICENSES,
    NATIVE_ARCH_INPUT_BOUND,
    NATIVE_ARCH_PATCH_BOUND,
    RECIPE_VERSION,
    ROOT,
    VALID_BUILD_SYSTEMS,
    fail,
    gentoo_category,
    gentoo_version,
    load_targets,
    rust_version,
    source_filename
)
from tideforge_build import (
    autoreconf_enabled,
    build_environment,
    cargo_build_flags,
    cargo_config_commands,
    cargo_lock_flag,
    cmake_generator,
    cmake_options,
    configure_options,
    custom_commands,
    debug_package_enabled,
    go_module_mode,
    go_options,
    meson_options,
    prepare_commands,
    target_custom_commands,
    target_recipe
)
from tideforge_recipe import (
    resolve_capabilities,
    source_entries
)

__all__ = ['validate_source', 'validate_deb_packages', 'verify_metadata', 'validate_verify', 'portable_payload_contract', 'upstream_deb_packaging', 'native_deb_source', 'arch_install_script', 'native_arch_pkgbuild', 'arch_metadata', 'validate']


def validate_source(source: dict, *, auxiliary: bool) -> None:
    if not isinstance(source, dict) or not source.get("url", "").startswith("https://"):
        fail("source.url must use HTTPS")
    if not re.fullmatch(r"[0-9a-f]{64}", str(source.get("sha256", ""))):
        fail("source.sha256 must be a 64-character lowercase SHA-256")
    # Fedora dist-git serves `raw/<ref>/f/<file>`, and a branch name like
    # `rawhide` is a moving tip: when Fedora rebases the package to a new
    # upstream version the old per-version filename disappears and every recipe
    # pinned to the branch starts 404ing at fetch time. Require an immutable
    # commit id so a recipe's sources stay fetchable for as long as its
    # checksums claim they are.
    ref = DIST_GIT_RAW_REF.match(source["url"])
    if ref and not re.fullmatch(r"[0-9a-f]{40}", ref.group(1)):
        fail(f"dist-git source.url must pin a commit, not the mutable ref {ref.group(1)!r}")
    source_filename(source, 0)
    if auxiliary:
        destination = source.get("destination")
        if (
            not isinstance(destination, str)
            or not destination
            or destination.startswith("/")
            or ".." in Path(destination).parts
        ):
            fail("auxiliary sources require a relative destination")
        extract = source.get("extract", True)
        if not isinstance(extract, bool):
            fail("auxiliary source.extract must be a boolean")
        strip_components = source.get("strip_components", 1)
        if not isinstance(strip_components, int) or strip_components < 0:
            fail("auxiliary source.strip_components must be a non-negative integer")
        targets = source.get("targets", ["any"])
        if (
            not isinstance(targets, list)
            or not targets
            or not all(isinstance(item, str) and item for item in targets)
        ):
            fail("auxiliary source.targets must be a non-empty list of targets")


def validate_deb_packages(recipe: dict) -> None:
    """A split DEB's development half has to declare the runtime half itself.

    RPM's automatic dependency generator follows the unversioned `.so` symlink a
    -devel subpackage ships and derives a soname requirement on the package that
    owns the real library, so the el10 half of the split contract holds without
    the recipe saying anything. dpkg has no equivalent: dpkg-shlibdeps inspects
    ELF objects only, and a symlink is not one, so a rendered -dev package
    carries `${shlibs:Depends}, ${misc:Depends}` and those expand to nothing.
    `apt-get install libxfconf-0-dev` then installed headers with no library and
    no xfconf-query behind them:

        assert-xfconf-split: installing libxfconf-0-dev did not pull in libxfconf-0-4

    Debian expects the relation to be spelled out, so require it here instead of
    letting the next split package rediscover the same silence.
    """
    packages = recipe.get("outputs", {}).get("deb", {}).get("packages", [])
    names = {package.get("name") for package in packages}
    for package in packages:
        depends = package.get("depends", [])
        if not isinstance(depends, list) or not all(isinstance(item, str) for item in depends):
            fail(
                f"outputs.deb.packages[{package.get('name')}].depends must be a list of Debian "
                "relations"
            )
        if len(packages) < 2:
            continue
        if not any(
            str(path).lstrip("/").startswith("usr/include") for path in package.get("files", [])
        ):
            continue
        declared = {relation.split("(")[0].strip() for relation in depends}
        if not declared & (names - {package.get("name")}):
            fail(
                f"outputs.deb.packages[{package.get('name')}] ships headers but depends on no "
                "sibling "
                "package: a -dev half must declare the runtime half, e.g. "
                "depends: [\"<runtime-package> (= ${binary:Version})\"]"
            )


def verify_metadata(recipe: dict, target: str) -> dict[str, str]:
    """Return how this recipe proves itself installed, for one target.

    The gate used to carry `smoke` and `install_name` as hand-written matrix
    keys, which is why a recipe could declare a target that no cell ever built
    (#139): nothing tied the two together. A recipe now states how to verify
    itself, so the cell can be derived rather than remembered.

    `install_name` defaults to the recipe name. A target may override it where
    the rendered binary package genuinely differs -- xfconf produces `xfconf`
    on el10 and `libxfconf-0-4` on ubuntu and debian.
    """
    block = recipe.get("verify") or {}
    resolved = {
        "smoke": block.get("smoke"),
        "install_name": block.get("install_name", recipe["name"]),
    }
    resolved.update(
        {
            key: value
            for key, value in (block.get("targets") or {}).get(target, {}).items()
            if key in {"smoke", "install_name"}
        }
    )
    return resolved


def validate_verify(recipe: dict) -> None:
    """Schema-check the `verify` block.

    Nothing rejected unknown top-level keys, so a mistyped block would simply
    be ignored -- a silently absent assertion, which is the same defect class
    #139 was about. Check it explicitly instead.
    """
    block = recipe.get("verify")
    if block is None:
        return
    if not isinstance(block, dict):
        fail("verify must be a mapping")
    unknown = set(block) - {"smoke", "install_name", "targets", "artifact"}
    if unknown:
        fail(f"unknown verify key(s): {sorted(unknown)}")
    if "artifact" in block:
        try:
            artifact_contract.validate_contract(block["artifact"])
        except artifact_contract.ContractError as error:
            fail(str(error))
    if not isinstance(block.get("smoke", ""), str) or not block.get("smoke", "").strip():
        fail("verify.smoke must be a non-empty string")
    if "install_name" in block and not isinstance(block["install_name"], str):
        fail("verify.install_name must be a string")
    overrides = block.get("targets", {})
    if not isinstance(overrides, dict):
        fail("verify.targets must be a mapping of target to overrides")
    for name, override in overrides.items():
        if name not in recipe["targets"]:
            fail(f"verify.targets names {name!r}, which the recipe does not enable")
        if not isinstance(override, dict):
            fail(f"verify.targets.{name} must be a mapping")
        unknown = set(override) - {"smoke", "install_name"}
        if unknown:
            fail(f"unknown verify.targets.{name} key(s): {sorted(unknown)}")


def portable_payload_contract(recipe: dict) -> dict | None:
    """Detect recipes the handler can safely build independently of a distro.

    This is deliberately a property of Tideforge's implementation, not a
    promise copied into each package manifest.  Data installs contain no ABI,
    while the standardized Go handler can attempt a CGO-disabled build and
    prove the resulting ELF is fully static before it is reused.  Anything the
    carrier cannot faithfully represent stays on the existing native path.
    """
    outputs = recipe.get("outputs", {})
    if len(outputs.get("deb", {}).get("packages", [])) > 1 or outputs.get("rpm", {}).get(
        "subpackages"
    ):
        return None
    if recipe.get("build_system") == "data":
        return {"mode": "portable-payload", "architecture": "noarch"}
    if recipe.get("build_system") == "go":
        environment = recipe.get("build", {}).get("environment", {})
        if str(environment.get("CGO_ENABLED", "0")) != "0":
            return None
        return {
            "mode": "portable-payload",
            "architecture": "per-arch",
            "probe": "fully-static-elf",
        }
    return None


def upstream_deb_packaging(recipe: dict) -> dict | None:
    """Validate a rebuild of upstream's own Debian packaging at a release tag.

    The primary source is the project's release-tag archive. The single
    auxiliary source is the same project's packaging commit (elementary keeps
    debian/ on a `deb-packaging` branch), extracted over the source root. Both
    come from the same GitHub repository and are checksum-locked. Tideforge
    regenerates nothing: it adds one changelog entry. Its version is
    `<version>+tunaN` for a 3.0 (native) tree and `<version>-0tunaN` for a
    3.0 (quilt) one, whose orig tarball is the release-tag archive.

    `snapshot` pins a full upstream commit instead of a tag, for a release
    that cannot build on the target (greeter and wingpanel tags predate
    mutter 50, which resolute ships). The version is then
    `<base>+git<date>.<short sha>`, which sorts below the next real tag, and
    the packaging must still name `base` as its release. Switch the recipe
    back to a tag when upstream releases one.
    """
    deb = recipe.get("outputs", {}).get("deb", {})
    if "upstream_packaging" not in deb:
        return None
    if "native_source" in deb:
        fail("outputs.deb may declare native_source or upstream_packaging, not both")
    upstream = deb["upstream_packaging"]
    if not isinstance(upstream, dict) or not (
        {"suite", "debian_tree", "format"} <= set(upstream)
        <= {"suite", "debian_tree", "format", "snapshot", "patches"}
    ):
        fail("outputs.deb.upstream_packaging requires suite, debian_tree and format "
             "(and optionally snapshot and patches)")
    if upstream["format"] not in UPSTREAM_PACKAGING_FORMATS:
        fail("upstream_packaging.format must be one of: " + ", ".join(UPSTREAM_PACKAGING_FORMATS))
    targets = recipe.get("targets")
    if (not isinstance(targets, list) or len(targets) != 1
            or UPSTREAM_PACKAGING_SUITES.get(targets[0]) != upstream["suite"]):
        fail("upstream Debian packaging requires one target and that target's suite: "
             + ", ".join(f"{t} ({s})" for t, s in UPSTREAM_PACKAGING_SUITES.items()))
    version = str(recipe["version"])
    snapshot = upstream.get("snapshot")
    if snapshot is None:
        packaged = version
        archive = f"refs/tags/{version}.tar.gz"
    else:
        if (not isinstance(snapshot, dict)
                or not {"base", "commit", "date"} <= set(snapshot)
                <= {"base", "commit", "date", "unreleased"}
                or not re.fullmatch(r"[0-9a-f]{40}", str(snapshot["commit"]))
                or not re.fullmatch(r"20[0-9]{6}", str(snapshot["date"]))
                or not isinstance(snapshot.get("unreleased", False), bool)):
            fail("upstream_packaging.snapshot requires base, a full commit and a YYYYMMDD date")
        packaged = str(snapshot["base"])
        archive = f"{snapshot['commit']}.tar.gz"
        # base is the release the packaging names. A released base takes
        # +git (above it); a base upstream has packaged but not tagged yet
        # takes ~git, so that release, when tagged, still sorts above it.
        mark = "~" if snapshot.get("unreleased") else "+"
        if version != f"{packaged}{mark}git{snapshot['date']}.{snapshot['commit'][:7]}":
            fail(f"a snapshot version must be <base>{mark}git<date>.<first 7 of the commit>")
    if not re.fullmatch(r"[0-9][0-9A-Za-z.~]*", packaged):
        fail("upstream packaging version must be the bare upstream release version")
    release = recipe.get("release")
    if not isinstance(release, str) or not re.fullmatch(r"tuna[1-9][0-9]*", release):
        fail("upstream packaging release must be tunaN")
    sources = recipe.get("sources", [])
    if len(sources) != 1:
        fail("upstream packaging closure is exactly its packaging archive")
    tree = sources[0]
    if source_filename(tree, 1) != upstream["debian_tree"]:
        fail("upstream_packaging.debian_tree must name the checksum-locked packaging archive")
    if (tree.get("destination") != "." or tree.get("strip_components", 1) != 1
            or tree.get("extract", True) is not True or "targets" in tree):
        fail("upstream packaging must extract its top directory at the source root, "
             "for every target")
    primary = GITHUB_ARCHIVE.fullmatch(str(recipe["source"].get("url", "")))
    packaging = GITHUB_ARCHIVE.fullmatch(str(tree.get("url", "")))
    if primary is None or packaging is None or primary.groups()[:2] != packaging.groups()[:2]:
        fail("upstream source and packaging must be archives of the same GitHub repository")
    if primary.group(3) != archive:
        fail("upstream source must be the release-tag archive of the recipe version, "
             "or the snapshot commit's archive")
    if not re.fullmatch(r"[0-9a-f]{40}\.tar\.gz", packaging.group(3)):
        fail("upstream packaging must be pinned to a full commit, not a branch")
    # Packaging fixes only: each patch is recipe-owned, checksum-locked and,
    # at assembly, may touch nothing outside debian/.
    patches = upstream.get("patches", [])
    if not isinstance(patches, list):
        fail("upstream_packaging.patches must be a list")
    for patch in patches:
        if not isinstance(patch, dict) or set(patch) != {"path", "sha256"}:
            fail("each upstream packaging patch requires path and sha256")
        path = Path(str(patch["path"]))
        if (path.is_absolute() or ".." in path.parts
                or path.parent != Path("packages") / recipe["name"] / "patches"
                or not path.name.endswith(".patch") or not (ROOT / path).is_file()):
            fail("an upstream packaging patch must be a .patch in this recipe's patches directory")
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != patch["sha256"]:
            fail("upstream packaging patch checksum mismatch")
    return {**upstream, "packaged": packaged, "patches": patches,
            "version": UPSTREAM_PACKAGING_FORMATS[upstream["format"]].format(
                version=version, release=release)}


def native_deb_source(recipe: dict) -> dict | None:
    """Validate the owned Ubuntu source-package contract before any assembly."""
    deb = recipe.get("outputs", {}).get("deb", {})
    if "native_source" not in deb:
        return None
    native = deb["native_source"]
    if not isinstance(native, dict) or set(native) != {
        "version",
        "suite",
        "dsc",
        "debian_tar",
        "patch",
    }:
        fail("outputs.deb.native_source requires version, suite, dsc, debian_tar and patch")
    if recipe.get("targets") != ["ubuntu"] or native["suite"] != "resolute":
        fail("native Debian source packaging requires the Ubuntu Resolute target")
    upstream = str(recipe["version"])
    version = native["version"]
    release = recipe.get("release")
    if not isinstance(version, str) or not re.fullmatch(
        re.escape(upstream) + r"-[0-9A-Za-z.+~]+", version
    ):
        fail(
            "native source version must name the recipe's exact upstream version "
            "and Debian revision"
        )
    if not isinstance(release, str) or not re.fullmatch(
        re.escape(version.split("-", 1)[1]) + r"\+tuna[1-9][0-9]*", release
    ):
        fail(
            "native source release must append a positive +tunaN revision "
            "to the original Debian revision"
        )
    expected = {
        "dsc": f"{recipe['name']}_{version}.dsc",
        "debian_tar": f"{recipe['name']}_{version}.debian.tar.xz",
    }
    extras = {
        source_filename(source, index): source
        for index, source in enumerate(recipe.get("sources", []), 1)
    }
    if len(recipe.get("sources", [])) != 2 or len(extras) != 2:
        fail("native source closure requires exactly its Debian archive and signed dsc")
    if source_filename(recipe["source"], 0) != f"{recipe['name']}_{upstream}.orig.tar.xz":
        fail("native source primary archive must retain its original Debian filename")
    for key, filename in expected.items():
        if native[key] != filename or filename not in extras:
            fail(f"native source {key} must reference its checksum-locked auxiliary source")
    packaging = extras[expected["debian_tar"]]
    descriptor = extras[expected["dsc"]]
    if (
        packaging.get("destination") != "."
        or packaging.get("strip_components", 1) != 0
        or packaging.get("extract", True) is not True
    ):
        fail("native Debian packaging must extract unchanged at the source root")
    if (
        descriptor.get("extract", True) is not False
        or descriptor.get("destination") != f".tuna-source/{expected['dsc']}"
    ):
        fail("native source dsc must be retained under .tuna-source without extraction")
    if any("targets" in source for source in recipe.get("sources", [])):
        fail("native source closure may not filter auxiliary sources by target")
    patch = native["patch"]
    if not isinstance(patch, dict) or set(patch) != {"path", "sha256"}:
        fail("native source patch requires path and sha256")
    path = Path(str(patch["path"]))
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.parent != Path("packages") / recipe["name"] / "patches"
    ):
        fail("native source patch must belong to this owned recipe's patches directory")
    if not path.name.endswith(".patch") or not (ROOT / path).is_file():
        fail("native source patch must be a maintained .patch file")
    if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != patch["sha256"]:
        fail("native source patch checksum mismatch")
    return native


def arch_install_script(recipe: dict) -> tuple[str, str] | None:
    """Return a reviewed recipe-owned pacman scriptlet without regenerating it."""
    metadata = recipe.get("outputs", {}).get("arch", {})
    if not isinstance(metadata, dict) or "install_script" not in metadata:
        return None
    script = metadata["install_script"]
    if not isinstance(script, dict) or set(script) != {"path", "sha256"}:
        fail("outputs.arch.install_script requires path and sha256")
    path = Path(str(script["path"]))
    owner = ROOT / "packages" / recipe["name"]
    source = ROOT / path
    if (path.is_absolute() or any(part in {"", ".", ".."} for part in str(path).split("/"))
            or not path.name.endswith(".install") or source.is_symlink()
            or not source.resolve().is_relative_to(owner.resolve()) or not source.is_file()):
        fail("Arch install script must be a recipe-owned regular .install file")
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != script["sha256"]:
        fail("Arch install script checksum mismatch")
    if b"\0" in payload:
        fail("Arch install script must be UTF-8 shell text")
    try:
        content = payload.decode("utf-8")
    except UnicodeDecodeError:
        fail("Arch install script must be UTF-8 shell text")
    return f"{recipe['name']}.install", content


def native_arch_pkgbuild(recipe: dict) -> dict | None:
    """Keep maintained native Arch packaging instead of flattening split outputs."""
    arch = recipe.get("outputs", {}).get("arch", {})
    if "native_pkgbuild" not in arch:
        return None
    native = arch["native_pkgbuild"]
    required = {"path", "sha256", "packages", "files"}
    if (not isinstance(native, dict) or not required <= set(native)
            or set(native) - required - {"optional_packages"}):
        fail("outputs.arch.native_pkgbuild requires path, sha256, packages and files")
    if recipe.get("targets") != ["arch"]:
        fail("native Arch packaging requires the Arch target only")
    packages = native["packages"]
    optional = native.get("optional_packages", [])
    if not isinstance(packages, list) or not packages or not isinstance(optional, list):
        fail("native Arch required and optional packages must be lists")
    names = packages + optional
    if (not all(isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9+._-]*", name)
                for name in names)
            or len(set(names)) != len(names) or recipe["name"] not in packages):
        fail("native Arch packages must uniquely name the recipe and every split output")
    if not isinstance(native["files"], list) or len(native["files"]) > NATIVE_ARCH_PATCH_BOUND:
        fail("native Arch files must be a list of at most 16 patches")
    directory = Path("packages") / recipe["name"]
    inputs = [{"path": native["path"], "sha256": native["sha256"]}, *native["files"]]
    names = set()
    for index, item in enumerate(inputs):
        if not isinstance(item, dict) or set(item) != {"path", "sha256"}:
            fail("native Arch inputs require path and sha256")
        path = Path(str(item["path"]))
        expected_parent = directory if index == 0 else directory / "patches"
        if (path.is_absolute() or ".." in path.parts or path.parent != expected_parent
                or (index == 0 and path.name != "PKGBUILD")
                or (index != 0 and path.suffix != ".patch") or path.name in names):
            fail("native Arch inputs must be the recipe's PKGBUILD and distinct owned patches")
        absolute = ROOT / path
        if (not absolute.is_file() or absolute.is_symlink()
                or not absolute.resolve().is_relative_to((ROOT / directory).resolve())):
            fail("native Arch input must be a regular file inside its owned recipe")
        with absolute.open("rb") as stream:
            content = stream.read(NATIVE_ARCH_INPUT_BOUND + 1)
        if len(content) > NATIVE_ARCH_INPUT_BOUND:
            fail("native Arch input exceeds its 1 MiB bound")
        if hashlib.sha256(content).hexdigest() != item["sha256"]:
            fail("native Arch input checksum mismatch")
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            fail("native Arch input must be UTF-8 text")
        names.add(path.name)
    return native


def arch_metadata(recipe: dict) -> dict[str, list[str]]:
    """Native pacman replacement relations and exact config-file paths."""
    metadata = recipe.get("outputs", {}).get("arch", {})
    if not isinstance(metadata, dict) or set(metadata) - {
        "conflicts",
        "replaces",
        "backup",
        "options",
        "install_script",
        "native_pkgbuild",
    }:
        fail(
            "outputs.arch supports conflicts, replaces, backup, options, install_script and "
            "native_pkgbuild"
        )
    arch_install_script(recipe)
    arrays = {
        key: value
        for key, value in metadata.items()
        if key not in {"install_script", "native_pkgbuild"}
    }
    for key, values in arrays.items():
        if not isinstance(values, list) or not all(
            isinstance(value, str) and value for value in values
        ):
            fail(f"outputs.arch.{key} must be a list of non-empty strings")
        if len(values) != len(set(values)):
            fail(f"outputs.arch.{key} must not repeat entries")
        if key == "backup":
            for value in values:
                if (
                    value.startswith("/")
                    or any(part in {"", ".", ".."} for part in value.split("/"))
                    or any(character.isspace() or ord(character) < 32 for character in value)
                    or any(character in value for character in "*?[]\\")
                    or value not in recipe["files"]["common"]
                ):
                    fail("outputs.arch.backup must name exact relative files in files.common")
    return arrays


def validate(recipe: dict, target: str | None = None) -> None:
    if recipe.get("schema") != 1:
        fail("schema must be 1")
    for field in (
        "name",
        "version",
        "summary",
        "description",
        "license",
        "source",
        "build_system",
        "files",
        "targets",
    ):
        if not recipe.get(field):
            fail(f"{field} is required")
    if not re.fullmatch(r"[a-z0-9][a-z0-9+._-]*", str(recipe["name"])):
        fail("name must be a lowercase package identifier")
    if not RECIPE_VERSION.fullmatch(str(recipe["version"])):
        fail("version must be digits/letters/./+, with an optional ~<letter>... prerelease suffix")
    for index, source in enumerate(source_entries(recipe)):
        validate_source(source, auxiliary=index > 0)
    if recipe["build_system"] not in VALID_BUILD_SYSTEMS:
        fail(f"build_system must be one of {sorted(VALID_BUILD_SYSTEMS)}")
    if recipe["build_system"] == "cmake":
        cmake_options(recipe)
        cmake_generator(recipe)
    if recipe["build_system"] == "meson":
        meson_options(recipe)
    if recipe["build_system"] == "cargo":
        cargo_lock_flag(recipe)
        cargo_build_flags(recipe)
        cargo_config_commands(recipe)
    if recipe["build_system"] == "go":
        go_options(recipe)
        go_module_mode(recipe)
    target_custom_commands(recipe, "build")
    target_custom_commands(recipe, "install")
    if recipe["build_system"] == "custom":
        custom_commands(recipe, "build")
        custom_commands(recipe, "install", "{destdir}")
        cargo_config_commands(recipe)
    prepare_commands(recipe)
    build_environment(recipe)
    target_recipe(recipe, target)
    validate_verify(recipe)
    debug_package_enabled(recipe)
    autoreconf_enabled(recipe)
    configure_options(recipe)
    arch_metadata(recipe)
    targets = load_targets()
    requested = recipe["targets"]
    if not isinstance(requested, list) or not requested:
        fail("targets must be a non-empty list")
    for item in requested:
        if item not in targets:
            fail(f"unknown target: {item}")
        try:
            factory_contract.recipe_architectures(recipe, item, targets[item])
        except factory_contract.ContractError as error:
            fail(str(error))
    if target and target not in requested:
        fail(f"recipe does not enable target: {target}")
    for source in source_entries(recipe)[1:]:
        unknown_targets = sorted(set(source.get("targets", [])) - set(requested))
        if unknown_targets:
            fail(
                f"auxiliary source {source_filename(source, 0)} names target(s) {unknown_targets} "
                "the recipe does not enable"
            )
    for dependency_kind in ("build", "runtime"):
        dependency_data = recipe.get("dependencies", {}).get(dependency_kind, {})
        capabilities = dependency_data.get("capabilities", [])
        if not isinstance(capabilities, list) or not all(
            isinstance(item, str) for item in capabilities
        ):
            fail(f"dependencies.{dependency_kind}.capabilities must be a list of capability names")
        for requested_target in requested:
            resolve_capabilities(capabilities, requested_target)
    rust_version(recipe)
    if any(targets[item].get("format") == "gpkg" for item in requested):
        # Everything the ebuild renderer would otherwise refuse at build time.
        gentoo_category(recipe)
        gentoo_version(recipe["version"])
        if str(recipe["license"]) not in GENTOO_LICENSES:
            fail(f"license {recipe['license']!r} has no Gentoo mapping in GENTOO_LICENSES")
        if recipe["build_system"] != "custom":
            fail("a gpkg target needs build_system: custom "
                 "(the only one the ebuild renderer supports)")
    if not recipe["files"].get("common"):
        fail("files.common must list installed paths")
    validate_deb_packages(recipe)
    native_deb_source(recipe)
    upstream_deb_packaging(recipe)
    native_arch_pkgbuild(recipe)
    for item in recipe.get("install", {}).get("files", []) + recipe.get("install", {}).get(
        "directories", []
    ):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("source"), str)
            or not isinstance(item.get("destination"), str)
        ):
            fail("install.files entries need source and destination")
        if (
            item["source"].startswith("/")
            or item["destination"].startswith("/")
            or ".." in Path(item["source"]).parts
            or ".." in Path(item["destination"]).parts
        ):
            fail("install.files paths must stay relative")
    for item in recipe.get("install", {}).get("generated_files", []):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("destination"), str)
            or not isinstance(item.get("content"), str)
        ):
            fail("install.generated_files entries need destination and content")
        if item["destination"].startswith("/") or ".." in Path(item["destination"]).parts:
            fail("install.generated_files destinations must stay relative")
