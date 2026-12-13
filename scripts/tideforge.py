#!/usr/bin/env python3
"""Tideforge: render one TunaOS recipe into native package metadata.

This deliberately owns the repetitive packaging boilerplate.  Recipes retain
small target-specific dependency overrides, because distro package names and
toolchain availability are real compatibility constraints.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shlex
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / "manifests" / "package-factory.yaml"
sys.path.insert(0, str(ROOT / "scripts"))
import artifact_contract  # noqa: E402
import factory_contract  # noqa: E402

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


def generated_file_content_argument(content: str) -> str:
    """Return a declared file's content as one-line `printf` arguments.

    Quoting the content as a single literal embeds real newlines in the emitted
    command. RPM's %install and Arch's package() are shell scripts, so that
    worked there, but every LINE of a debian/rules recipe is its own /bin/sh
    invocation: the first line arrived as `printf %s 'prefix=/usr` and the deb
    build died with "Syntax error: Unterminated quoted string" (wayland-protocols
    on ubuntu and debian). One argument per line keeps the command on a single
    line for all three renderers while writing byte-identical content.
    """
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return " ".join(shlex.quote(line) for line in lines)


def install_commands(recipe: dict, destination_root: str, *, make_escape: bool = False) -> str:
    commands: list[str] = []
    for item in recipe.get("install", {}).get("files", []):
        commands.append(
            f"install -Dm{item.get('mode', '0644')} {item['source']} "
            f"{destination_root}/{item['destination']}"
        )
    for item in recipe.get("install", {}).get("generated_files", []):
        destination = f"{destination_root}/{item['destination']}"
        commands.append(f"install -d {Path(destination).parent}")
        commands.append(
            f"printf '%s\\n' {generated_file_content_argument(item['content'])} > {destination}"
        )
        commands.append(f"chmod {item.get('mode', '0644')} {destination}")
    rendered = "\n".join(commands)
    # debian/rules is a Makefile, so make expands $ before /bin/sh ever sees it:
    # the `${prefix}` and `${pc_sysrootdir}` references in a generated pkg-config
    # file would reach the shell empty. Doubling restores the literal $.
    return rendered.replace("$", "$$") if make_escape else rendered


def install_directories(
    recipe: dict, destination_root: str, *, exclude_generated_debian: bool = False
) -> str:
    commands: list[str] = []
    for item in recipe.get("install", {}).get("directories", []):
        commands.append(f"install -d {destination_root}/{item['destination']}")
        # Debian's package staging directory lives below the unpacked source.
        # A release archive rooted at `.` would otherwise recursively copy that
        # generated directory into its own destination during dh_auto_install.
        if exclude_generated_debian and item["source"] == ".":
            commands.append(
                f'for entry in ./* ./.??*; do [ "$$entry" = "./debian" ] && continue; '
                '[ -e "$$entry" ] || continue; cp -a "$$entry" '
                f'{destination_root}/{item["destination"]}/; done'
            )
        else:
            commands.append(f"cp -a {item['source']}/. {destination_root}/{item['destination']}/")
    return "\n".join(commands)


def build_option(recipe: dict, option: str, default: str) -> str:
    return str(recipe.get("build", {}).get(option, default))


def cmake_options(recipe: dict) -> str:
    options = recipe.get("build", {}).get("cmake_options", [])
    if not isinstance(options, list) or not all(
        isinstance(option, str) and option.startswith("-D") for option in options
    ):
        fail("build.cmake_options must be a list of CMake -D options")
    return " ".join(options)


def meson_options(recipe: dict) -> str:
    options = recipe.get("build", {}).get("meson_options", [])
    if not isinstance(options, list) or not all(
        isinstance(option, str) and option.startswith("-D") for option in options
    ):
        fail("build.meson_options must be a list of Meson -D options")
    return " ".join(options)


def cmake_generator(recipe: dict) -> str:
    generator = recipe.get("build", {}).get("cmake_generator", "")
    if generator not in {"", "Ninja"}:
        fail("build.cmake_generator must be Ninja when set")
    return f"-G {generator}" if generator else ""


def debug_package_enabled(recipe: dict) -> bool:
    enabled = recipe.get("build", {}).get("debug_package", True)
    if not isinstance(enabled, bool):
        fail("build.debug_package must be a boolean")
    return enabled


def autoreconf_enabled(recipe: dict) -> bool:
    enabled = recipe.get("build", {}).get("autoreconf", False)
    if not isinstance(enabled, bool):
        fail("build.autoreconf must be a boolean")
    return enabled


def configure_options(recipe: dict) -> str:
    options = recipe.get("build", {}).get("configure_options", [])
    if not isinstance(options, list) or not all(
        isinstance(option, str) and option.startswith("--") for option in options
    ):
        fail("build.configure_options must be a list of configure -- options")
    return " ".join(options)


def cargo_options(recipe: dict) -> tuple[str, str, str]:
    """Return the Cargo workspace directory, package selector, and binary."""
    return (
        build_option(recipe, "working_directory", "."),
        build_option(recipe, "cargo_package", ""),
        build_option(recipe, "binary", recipe["name"]),
    )


def cargo_lock_flag(recipe: dict) -> str:
    """Return Cargo's lockfile enforcement flag for a recipe.

    Source releases should contain a lockfile that matches their manifest. A
    small number of upstream archives have only their root package version out
    of sync; those must declare an explicit reason before Tideforge permits
    Cargo to repair that metadata while retaining the pinned dependency set.
    """
    locked = recipe.get("build", {}).get("cargo_locked", True)
    if not isinstance(locked, bool):
        fail("build.cargo_locked must be a boolean")
    if not locked:
        reason = recipe.get("build", {}).get("cargo_lock_reason", "")
        if not isinstance(reason, str) or not reason.strip():
            fail("build.cargo_locked=false requires build.cargo_lock_reason")
        return ""
    return " --locked"


def cargo_build_flags(recipe: dict) -> str:
    """Return validated feature and offline flags for a Cargo source closure."""
    build = recipe.get("build", {})
    features = build.get("cargo_features", [])
    if not isinstance(features, list) or not all(
        isinstance(feature, str) and re.fullmatch(r"[A-Za-z0-9_./-]+", feature)
        for feature in features
    ):
        fail("build.cargo_features must be a list of Cargo feature names")
    no_default = build.get("cargo_no_default_features", False)
    offline = build.get("cargo_offline", False)
    if not isinstance(no_default, bool) or not isinstance(offline, bool):
        fail("build.cargo_no_default_features and build.cargo_offline must be booleans")
    return (
        (" --no-default-features" if no_default else "")
        + (f" --features {shlex.quote(','.join(features))}" if features else "")
        + (" --offline" if offline else "")
    )


def cargo_config_commands(recipe: dict) -> str:
    """Render a reviewed Cargo source-replacement configuration when needed."""
    config = recipe.get("build", {}).get("cargo_config", "")
    if not isinstance(config, str):
        fail("build.cargo_config must be a string")
    if not config:
        return ""
    return f"mkdir -p .cargo\nprintf %s {shlex.quote(config)} > .cargo/config.toml"


def prepare_commands(recipe: dict) -> str:
    """Return source-root preparation commands declared by a trusted recipe."""
    commands = recipe.get("build", {}).get("prepare", [])
    if not isinstance(commands, list) or not all(
        isinstance(command, str) and command.strip() for command in commands
    ):
        fail("build.prepare must be a list of non-empty commands")
    return "\n".join(commands)


def custom_commands(
    recipe: dict, key: str, destination_root: str = "", target: str | None = None
) -> str:
    """Render reviewed commands for source projects with nonstandard tooling.

    Tideforge still owns source provenance, dependencies, and native package
    metadata. This narrow escape hatch is for upstream projects whose install
    contract is legitimately `just`/`make`, rather than pretending they are a
    simple one-binary Cargo package. `{destdir}` is expanded by each renderer.

    `build.targets.<target>.commands` run BEFORE the common build commands
    and `install.targets.<target>.commands` AFTER the common install
    commands, in the same shell, for the one target that needs a step the
    others must not run (tuna-desktop's private gtk4-layer-shell on trixie).
    """
    block = recipe.get("build" if key == "build" else "install", {})
    commands = block.get("commands", [])
    if (
        not isinstance(commands, list)
        or not commands
        or not all(isinstance(command, str) and command.strip() for command in commands)
    ):
        fail(f"{key}.commands must be a non-empty list of commands")
    extra = target_custom_commands(recipe, key).get(target, []) if target else []
    ordered = [*extra, *commands] if key == "build" else [*commands, *extra]
    return "\n".join(command.replace("{destdir}", destination_root) for command in ordered)


def target_custom_commands(recipe: dict, key: str) -> dict[str, list[str]]:
    """Validate and return `<build|install>.targets`: target -> commands."""
    section = "build" if key == "build" else "install"
    overrides = recipe.get(section, {}).get("targets", {})
    if not isinstance(overrides, dict):
        fail(f"{section}.targets must be a mapping of target to commands")
    if overrides and recipe.get("build_system") != "custom":
        fail(f"{section}.targets is only rendered for build_system: custom")
    resolved: dict[str, list[str]] = {}
    for name, override in overrides.items():
        if name not in (recipe.get("targets") or []):
            fail(f"{section}.targets names {name!r}, which the recipe does not enable")
        if not isinstance(override, dict) or set(override) != {"commands"}:
            fail(f"{section}.targets.{name} must be a mapping with only `commands`")
        commands = override["commands"]
        if (
            not isinstance(commands, list)
            or not commands
            or not all(isinstance(command, str) and command.strip() for command in commands)
        ):
            fail(f"{section}.targets.{name}.commands must be a non-empty list of commands")
        resolved[name] = commands
    return resolved


def go_options(recipe: dict) -> tuple[str, str]:
    """Return validated Go build tag and linker-flag arguments."""
    tags = recipe.get("build", {}).get("go_tags", [])
    if not isinstance(tags, list) or not all(
        isinstance(tag, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", tag) for tag in tags
    ):
        fail("build.go_tags must be a list of Go build tags")
    ldflags = recipe.get("build", {}).get("go_ldflags", [])
    if not isinstance(ldflags, list) or not all(isinstance(flag, str) and flag for flag in ldflags):
        fail("build.go_ldflags must be a list of non-empty linker flags")
    tag_arg = f" -tags {shlex.quote(','.join(tags))}" if tags else ""
    ldflags_arg = f" -ldflags {shlex.quote(' '.join(ldflags))}" if ldflags else ""
    return tag_arg, ldflags_arg


def go_module_mode(recipe: dict) -> str:
    mode = recipe.get("build", {}).get("go_module_mode", "readonly")
    if mode not in {"readonly", "vendor"}:
        fail("build.go_module_mode must be readonly or vendor")
    return mode


def go_build_command(recipe: dict, binary: str, package: str, *, buildmode: str = "pie") -> str:
    """Render the portable Go build invocation for a recipe."""
    tags, ldflags = go_options(recipe)
    mode = f" -buildmode={buildmode}" if buildmode else ""
    return (
        f"go build{mode} -trimpath -mod={go_module_mode(recipe)}{tags}{ldflags} -o {binary} "
        f"{package}"
    )


def with_build_environment(recipe: dict, command: str) -> str:
    environment = build_environment(recipe)
    return f"{environment} {command}" if environment else command


def build_environment(recipe: dict) -> str:
    """Return validated shell assignments declared by a recipe.

    This is intentionally small: it covers upstream build workarounds without
    turning a declarative recipe into an arbitrary shell-script escape hatch.
    """
    environment = recipe.get("build", {}).get("environment", {})
    if not isinstance(environment, dict):
        fail("build.environment must be a mapping")
    assignments: list[str] = []
    for name, value in environment.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Z_][A-Z0-9_]*", name):
            fail("build.environment keys must be uppercase shell variable names")
        if not isinstance(value, str):
            fail("build.environment values must be strings")
        assignments.append(f"{name}={shlex.quote(value)}")
    return " ".join(assignments)


def build_environment_exports(recipe: dict) -> str:
    """Render shell exports when a custom build has several commands."""
    environment = recipe.get("build", {}).get("environment", {})
    # Reuse the normal validator before retaining quoted values intact.
    build_environment(recipe)
    return "\n".join(f"export {name}={shlex.quote(value)}" for name, value in environment.items())


def target_recipe(recipe: dict, target: str | None) -> dict:
    """Merge authored target environment before native compiler policy."""
    mapping = recipe.get("build", {}).get("environment_by_target", {})
    if not isinstance(mapping, dict):
        fail("build.environment_by_target must be a mapping")
    known = load_targets()
    for name, environment in mapping.items():
        if not isinstance(name, str) or name not in known or name not in recipe.get("targets", []):
            fail("build.environment_by_target declares an unknown or unsupported target")
        build_environment({"build": {"environment": environment}})
    if not mapping:
        return recipe
    result = copy.deepcopy(recipe)
    build = result.setdefault("build", {})
    build.pop("environment_by_target", None)
    environment = dict(build.get("environment", {}))
    environment.update(mapping.get(target, {}))
    build["environment"] = environment
    return result


def make_environment_exports(recipe: dict) -> str:
    """Render make `export` directives for debian/rules.

    A shell export cannot be used here. Every line of a make recipe runs in
    its OWN shell, so `export LIBS=-lgcc_s` written inside
    override_dh_auto_configure would not survive to the next line, let alone
    to dh_auto_build. Make's own export directive, declared at file scope,
    puts the variable into the environment of every recipe shell in the file.

    No shell quoting: make passes the directive's value through literally, so
    shlex.quote would export the quote characters themselves. Only `$` needs
    escaping, because make would otherwise expand it as a make variable.
    """
    environment = recipe.get("build", {}).get("environment", {})
    # Reuse the normal validator before retaining the raw values.
    build_environment(recipe)
    return "\n".join(
        f"export {name} := {value.replace('$', '$$')}" for name, value in environment.items()
    )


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


def source_filename(source: dict, index: int) -> str:
    filename = source.get("filename")
    if filename is None:
        filename = Path(source["url"].split("?", 1)[0]).name
    if not isinstance(filename, str) or not filename or Path(filename).name != filename:
        fail("source.filename must be a plain filename")
    return filename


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
    all_targets = load_targets()
    targets = recipe.get("targets")
    deb_targets = [
        item for item in (targets or [])
        if all_targets.get(item, {}).get("format") == "deb"
    ] if isinstance(targets, list) else []
    if (not isinstance(targets, list) or len(deb_targets) != 1
            or UPSTREAM_PACKAGING_SUITES.get(deb_targets[0]) != upstream["suite"]):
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
    deb_target = deb_targets[0]
    sources = [
        item for item in recipe.get("sources", [])
        if not isinstance(item, dict) or "targets" not in item or deb_target in item["targets"]
    ]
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


def rpm_build_lines(build_system: str, recipe: dict | None = None) -> tuple[str, str]:
    if build_system == "meson":
        options = meson_options(recipe or {})
        return f"%meson {options}\n%meson_build".rstrip(), "%meson_install"
    if build_system == "autotools":
        # build.environment was wired into the cargo and go paths only, so an
        # autotools recipe had no way to influence its own link line:
        # configure_options rejects anything not starting with "--", and
        # nothing prefixed %configure. libunwind needed LIBS=-lgcc_s and could
        # express it nowhere (#469), shipping an aarch64 library with four
        # undefined outline-atomics symbols.
        #
        # Exported on their own lines rather than prefixed onto %configure:
        # that macro expands to a multi-line script, so `VAR=x %configure`
        # would apply the assignment to its first command only.
        exports = build_environment_exports(recipe or {})
        prefix = f"{exports}\n" if exports else ""
        prefix += "autoreconf -fi\n" if autoreconf_enabled(recipe or {}) else ""
        options = configure_options(recipe or {})
        # Delete libtool archives explicitly. EL10's rpm strips them in
        # brp-remove-la-files, so the el10 gate never sees them; openSUSE's
        # rpm keeps them and fails the build with "Installed (but unpackaged)
        # file(s) found: *.la" -- exactly how the libunwind-devel Tumbleweed
        # cell died on its first run.
        return (
            f"{prefix}%configure {options}\n%make_build".rstrip(),
            "%make_install\nfind %{buildroot} -type f -name '*.la' -delete",
        )
    if build_system == "cargo":
        return "%cargo_build", "%cargo_install"
    if build_system == "go":
        return go_build_command(
            recipe or {}, "%{name}", "."
        ), "install -Dm0755 %{name} %{buildroot}%{_bindir}/%{name}"
    if build_system == "data":
        return ":", ":"
    if build_system == "python":
        return "%pyproject_wheel", "%pyproject_install"
    if build_system == "custom":
        return custom_commands(recipe or {}, "build"), custom_commands(
            recipe or {}, "install", "%{buildroot}"
        )
    options = " ".join(filter(None, [cmake_generator(recipe or {}), cmake_options(recipe or {})]))
    return f"%cmake {options}\n%cmake_build".rstrip(), "%cmake_install"


def ships_a_shared_library(paths: list[str]) -> bool:
    """Whether a file list installs a versioned shared library.

    Matches `libfoo.so.1`, `libfoo.so.1.0.4` and the globs recipes write for
    them (`usr/lib64/libcpptrace.so*`), while ignoring a bare `libfoo.so`
    development symlink on its own -- that alone needs no ldconfig.
    """
    for path in paths:
        name = path.rsplit("/", 1)[-1]
        if ".so" not in name:
            continue
        tail = name.split(".so", 1)[1]
        if tail.startswith(".") or tail.startswith("*"):
            return True
    return False


def rpm_ldconfig_scriptlets(recipe: dict) -> str:
    """`%post`/`%postun` ldconfig for every RPM subpackage shipping a library.

    Fedora and EL do not need these: their glibc carries RPM FILE TRIGGERS
    that run ldconfig for anything landing in a library directory, so a spec
    omitting them still ends up with a correct cache. openSUSE has no such
    trigger. cpptrace-devel installed cleanly on Tumbleweed and then failed
    its own smoke contract:

        ldconfig -p | grep -F libcpptrace.so.1     -> no match, exit 1

    while both el10 cells passed the identical assertion. rpmlint had been
    reporting the cause on every openSUSE build all along:

        E: library-without-ldconfig-postin  /usr/lib64/libcpptrace.so.1.0.4
        E: library-without-ldconfig-postun  /usr/lib64/libcpptrace.so.1.0.4

    Written as `%post -p /sbin/ldconfig` rather than Fedora's
    `%ldconfig_scriptlets`, because that macro is not defined on openSUSE --
    using it would leave the literal text in the spec on the one distro that
    actually needs the scriptlet.
    """
    rpm_output = recipe.get("outputs", {}).get("rpm", {})
    blocks: list[str] = []
    if ships_a_shared_library(list(rpm_output.get("files", recipe["files"]["common"]))):
        blocks.append("%post -p /sbin/ldconfig")
        blocks.append("%postun -p /sbin/ldconfig")
    for subpackage in rpm_output.get("subpackages", []):
        if ships_a_shared_library(list(subpackage.get("files", []))):
            blocks.append(f"%post {subpackage['name']} -p /sbin/ldconfig")
            blocks.append(f"%postun {subpackage['name']} -p /sbin/ldconfig")
    return "\n".join(blocks)


def rpm_subpackage_block(subpackage: dict) -> str:
    # A -devel (or similarly split-out) subpackage ships only the unversioned
    # .so symlink, headers, and pkg-config metadata; the runtime library and any
    # daemons live in the main package. Installing the subpackage alone is
    # therefore useless -- and the supported-target smoke test proved it: pulling
    # in libseat-devel by itself left `seatd` absent, so `seatd -h` exited 127.
    # Emit any recipe-declared `requires` (e.g. the main package with %{?_isa})
    # so the dependency closure resolves the way RPM convention expects.
    header = [f"%package {subpackage['name']}", f"Summary: {subpackage['summary']}"]
    for dependency in subpackage.get("requires", []):
        header.append(f"Requires: {dependency}")
    header.append("")
    header.append(f"%description {subpackage['name']}")
    header.append(subpackage.get("description", subpackage["summary"]))
    header.append("")
    return "\n".join(header)


def alma_compiler_recipe_guard(recipe: dict) -> None:
    """Reject authored compiler resets; upstream build behavior still needs proof."""
    build = recipe.get("build", {})
    environment = build.get("environment", {})
    for name, value in environment.items():
        if name == "CARGO_ENCODED_RUSTFLAGS":
            fail("Alma encoded Rust flags require measured compiler adapter")
        if re.search(r"(?:-march=|-mcpu=|target-cpu=|target-feature=|GOAMD64=)", value):
            fail("Alma recipe CPU overrides must be expressed by compiler policy")
    material = json.dumps(
        {key: value for key, value in build.items() if key != "environment"}, sort_keys=True
    )
    material = re.sub(r'-mtls-dialect=gnu2(?=\s|["\\]|$)', '', material)
    if re.search(
        r"(?:-march=|-mcpu=|target-cpu=|target-feature=|GOAMD64=|(?:CFLAGS|CXXFLAGS|RUSTFLAGS|CPPFLAGS|FCFLAGS|FFLAGS|CC|CXX|FC|CMAKE_C_FLAGS|CMAKE_CXX_FLAGS)\s*=|\s-m(?!no-|tune=|64)[a-zA-Z])",
        material,
    ):
        fail("Alma build commands/options may not override CPU policy")


def render_rpm(recipe: dict, target: str) -> dict[str, str]:
    recipe = target_recipe(recipe, target)
    alma_environment = None
    if target in {"alma10", "alma10-kitten"}:
        alma_compiler_recipe_guard(recipe)
        alma_environment = build_environment_exports(recipe)
        recipe = copy.deepcopy(recipe)
        recipe.setdefault("build", {})["environment"] = {}
    build, install = rpm_build_lines(recipe["build_system"], recipe)
    prepare = prepare_commands(recipe)
    if prepare:
        build = f"{prepare}\n{build}"
    if recipe["build_system"] == "go":
        workdir = build_option(recipe, "working_directory", ".")
        binary = build_option(recipe, "binary", recipe["name"])
        package = build_option(recipe, "go_package", ".")
        build = (
            f"{prepare + chr(10) if prepare else ''}cd {workdir}\n"
            f"{with_build_environment(recipe, go_build_command(recipe, binary, package))}"
        )
        install = f"install -Dm0755 {workdir}/{binary} %{{buildroot}}%{{_bindir}}/{binary}"
    elif recipe["build_system"] == "cargo":
        workdir, cargo_package, binary = cargo_options(recipe)
        selector = f" --package {cargo_package}" if cargo_package else ""
        environment = " ".join(
            filter(None, [build_environment(recipe), "CARGO_PROFILE_RELEASE_DEBUG=1"])
        )
        prelude = "\n".join(filter(None, [prepare_commands(recipe), cargo_config_commands(recipe)]))
        build = (
            f"cd {workdir}\n{prelude + chr(10) if prelude else ''}{environment} cargo build "
            f"--release{cargo_lock_flag(recipe)}{cargo_build_flags(recipe)}{selector}"
        )
        install = (
            f"install -Dm0755 {workdir}/target/release/{binary} %{{buildroot}}%{{_bindir}}/{binary}"
        )
    elif recipe["build_system"] == "custom":
        build = "\n".join(
            filter(
                None,
                [
                    prepare_commands(recipe),
                    build_environment_exports(recipe),
                    cargo_config_commands(recipe),
                    custom_commands(recipe, "build", target=target),
                ],
            )
        )
        install = custom_commands(recipe, "install", "%{buildroot}", target)
    if alma_environment is not None:
        policy = (ROOT / "scripts/alma-compiler-policy.sh").read_text().replace("%", "%%")
        build = "\n".join(
            filter(
                None,
                [
                    "%set_build_flags",
                    alma_environment,
                    "export "
                    "TUNAOS_COMPILER_EVIDENCE_DIR=\"${TUNAOS_COMPILER_EVIDENCE_DIR:-%{_builddir}/tunaos-compiler-evidence}\"",
                    policy,
                    "tunaos_alma_compiler_policy %{_target_cpu}",
                    build,
                ],
            )
        )
    requires = "\n".join(f"BuildRequires: {dep}" for dep in target_dependencies(recipe, target))
    runtime_requires = "\n".join(
        f"Requires:       {dep}" for dep in target_runtime_dependencies(recipe, target)
    )
    provides = "\n".join(f"Provides:       {dep}" for dep in provides_entries(recipe))
    rpm_output = recipe.get("outputs", {}).get("rpm", {})
    files = "\n".join(
        f"/{path.lstrip('/')}" for path in rpm_output.get("files", recipe["files"]["common"])
    )
    subpackage_definitions = "\n".join(
        rpm_subpackage_block(subpackage)
        for subpackage in rpm_output.get("subpackages", [])
    )
    subpackage_files = "\n".join(
        f"%files {subpackage['name']}\n"
        + "\n".join(f"/{path.lstrip('/')}" for path in subpackage["files"])
        + "\n"
        for subpackage in rpm_output.get("subpackages", [])
    )
    source_directory = recipe["source"].get("directory", "%{name}-%{version}")
    # Release assets sometimes contain files directly at archive root rather
    # than a conventional name-version directory.  RPM's %autosetup cannot
    # safely use `-n .` (it attempts `rm -rf .`).  Create an isolated build
    # directory before unpacking such sources instead.
    prep = (
        "%setup -q -c -n %{name}-%{version}"
        if source_directory == "."
        else f"%autosetup -n {source_directory}"
    )
    auxiliary_sources = source_entries(recipe, target)[1:]
    if auxiliary_sources:
        unpack_auxiliary = "\n".join(
            (
                f"mkdir -p {shlex.quote(source['destination'])}\n"
                f"tar --extract --file %{{SOURCE{index}}} "
                f"--strip-components={source.get('strip_components', 1)} --directory "
                f"{shlex.quote(source['destination'])}"
                if source.get("extract", True)
                else f"install -Dm0644 %{{SOURCE{index}}} {shlex.quote(source['destination'])}"
            )
            for index, source in enumerate(auxiliary_sources, start=1)
        )
        prep = f"{prep}\n{unpack_auxiliary}"
    extra_install = "\n".join(
        filter(
            None,
            [install_commands(recipe, "%{buildroot}"), install_directories(recipe, "%{buildroot}")],
        )
    )
    # Tideforge's Go and data renderers do not produce RPM-compatible
    # debug-source payloads, and custom builds compile through opaque upstream
    # tooling (e.g. `just`/`cargo build --release`) that tideforge cannot force
    # to retain debuginfo -- an automatic debug package would be empty and abort
    # rpmbuild with "Empty %files file debugsourcefiles.list". Cargo builds
    # retain debuginfo so native RPM debug packages can be generated normally.
    rpm_preamble = ""
    if recipe["build_system"] in {"go", "data", "custom", "python"} or not debug_package_enabled(
        recipe
    ):
        rpm_preamble = "%global debug_package %{nil}\n"
    # openSUSE derives the CMake generator FROM %__builder rather than from
    # anything the spec passes: its %cmake emits -G"Unix Makefiles" unless
    # %__builder differs from %__make, and its %cmake_build expands to plain
    # `%__builder ... %{?_smp_mflags}`. A recipe asking for Ninja therefore
    # got a Ninja tree (our -G wins, being last) that %cmake_build then drove
    # with make -- "No targets specified and no makefile found. Stop." (#478).
    #
    # Setting %__builder fixes the whole chain at once: %cmake emits -GNinja
    # itself, %__builder_verbose becomes -v, %cmake_build runs `ninja -v`, and
    # %cmake_install runs `ninja install -C build`.
    #
    # Emitted for every RPM target rather than gated on the target name.
    # Fedora and EL never read %__builder -- zero references in both
    # cmake's macros.cmake.in and redhat-rpm-config/macros, checked against
    # rawhide -- so it is inert there, and a mechanism-driven emit cannot
    # regress the way a name list would when the next openSUSE-family target
    # is added. %__ninja is the sanctioned spelling and both distributions'
    # ninja packages define it; implied_capabilities guarantees one is
    # installed whenever this line is emitted.
    if recipe["build_system"] == "cmake" and cmake_generator(recipe):
        rpm_preamble += "%global __builder %__ninja\n"
    ldconfig_scriptlets = rpm_ldconfig_scriptlets(recipe)
    auxiliary_sources_str = "".join(
        f"Source{index}:        {rpm_source_field(source, index)}\n"
        for index, source in enumerate(auxiliary_sources, start=1)
    )
    spec = f"""{rpm_preamble}Name:           {recipe['name']}
Version:        {recipe['version']}
Release:        {recipe.get('release', 1)}%{{?dist}}
Summary:        {recipe['summary']}
License:        {recipe['license']}
Source0:        {rpm_source_field(recipe['source'], 0)}
{auxiliary_sources_str}{requires}
{runtime_requires}
{provides}

%description
{recipe['description']}

{subpackage_definitions}

%prep
{prep}

%build
{build}

%install
{install}
{extra_install}

{ldconfig_scriptlets}

%files
{files}

{subpackage_files}

%changelog
* Sat Jul 25 2026 TunaOS Package Factory <packages@tunaos.org> - {recipe['version']}-{recipe.get('release', 1)}
- Generated from package.yaml
"""
    return {f"{recipe['name']}.spec": spec}


def render_deb(recipe: dict, target: str) -> dict[str, str]:
    native = native_deb_source(recipe)
    if native is not None:
        patch = ROOT / native["patch"]["path"]
        changelog = (
            f"{recipe['name']} ({recipe['version']}-{recipe['release']}) "
            f"{native['suite']}; urgency=medium\n\n"
            "  * Correct native tuna-shell-gtk masked password-event deltas.\n"
            "    Preserve Ubuntu source packaging and raw-key privacy guards.\n\n"
            " -- TunaOS Package Factory <packages@tunaos.org>  Sat, 31 Oct 2026 00:00:00 +0000\n\n"
        )
        return {
            f"debian/patches/{patch.name}": patch.read_text(),
            "native-changelog": changelog,
        }
    upstream = upstream_deb_packaging(recipe)
    if upstream is not None:
        # The only file the factory contributes: upstream's debian/ is
        # authoritative, and the date is fixed so the source package is
        # reproducible.
        entry = [
            f"  * Rebuild upstream {recipe['version']} with upstream's own packaging",
            f"    for Ubuntu {upstream['suite']} (tunaOS#5433).",
        ]
        if "snapshot" in upstream:
            entry.append(f"  * Snapshot of upstream commit {upstream['snapshot']['commit']}.")
        return {
            "native-changelog": (
                f"{recipe['name']} ({upstream['version']}) {upstream['suite']}; urgency=medium\n\n"
                + "\n".join(entry) + "\n\n"
                " -- TunaOS Package Factory <packages@tunaos.org>  "
                "Fri, 04 Dec 2026 00:00:00 +0000\n\n"
            ),
        }
    # The Build-Depends line below always emits "debhelper-compat (= 13)", so a
    # recipe that also lists a bare "debhelper-compat" produces the relation
    # twice — once versioned, once not. dh reads the UNVERSIONED one and aborts
    # the build before it starts:
    #   dh: error: Could not parse desired debhelper compat level from
    #   relation: debhelper-compat
    # Dropped here rather than only in the recipes because packages/_template
    # carries the same entry, so every new recipe would inherit the bug.
    build_deps = ", ".join(
        dependency
        for dependency in target_dependencies(recipe, target)
        if dependency.split("(")[0].strip() != "debhelper-compat"
    )
    deb_output = recipe.get("outputs", {}).get("deb", {})
    binary_packages = deb_output.get(
        "packages",
        [
            {
                "name": recipe["name"],
                "summary": recipe["summary"],
                "description": recipe["description"],
                "files": recipe["files"]["common"],
            }
        ],
    )
    # A custom recipe that splits into several binary packages stages into
    # debian/tmp, as dh_auto_install does for a multi-package native build,
    # and the .install lists below carve that tree up between the packages
    # (gtk4-layer-shell's libgtk4-layer-shell0/-dev on noble). Installing into
    # debian/<source> instead would put every file in a package that does not
    # exist and ship empty debs.
    staged_split = recipe["build_system"] == "custom" and len(binary_packages) > 1
    install_root = "debian/tmp" if staged_split else f"debian/{recipe['name']}"
    recipe_runtime_dependencies = target_runtime_dependencies(recipe, target)
    provides_field = "".join(f"Provides: {provided}\n" for provided in provides_entries(recipe))
    step_scripts: dict[str, str] = {}
    package_stanzas = "\n".join(
        f"""Package: {package['name']}
Architecture: any
Depends: {', '.join(['${shlibs:Depends}', '${misc:Depends}', *recipe_runtime_dependencies, *package.get('depends', [])])}
{provides_field}Description: {package.get('summary', recipe['summary'])}
 {package.get('description', recipe['description'])}
"""
        for package in binary_packages
    )
    control = f"""Source: {recipe['name']}
Section: misc
Priority: optional
Maintainer: TunaOS Package Factory <packages@tunaos.org>
Build-Depends: debhelper-compat (= 13){', ' if build_deps else ''}{build_deps}
Standards-Version: 4.7.0
Rules-Requires-Root: no

{package_stanzas}
"""
    buildsystem = {
        "meson": "meson",
        "autotools": "autoconf",
        "cmake": "cmake",
        "python": "pybuild",
    }.get(recipe["build_system"])
    # debhelper's `cmake` buildsystem runs `make` in dh_auto_build regardless of
    # the generator. Passing -G Ninja through dh_auto_configure therefore wrote
    # build.ninja and then ran make against it, for every deb cell of a recipe
    # that asked for Ninja (run 32556308211):
    #
    #     cd obj-x86_64-linux-gnu && make -j4 ...
    #     make[1]: *** No targets specified and no makefile found.  Stop.
    #
    # cmake+ninja is debhelper's own generator-aware variant: it passes -GNinja
    # at configure time AND builds with ninja. The generator must then NOT be
    # passed by hand as well -- the configure line already carried debhelper's
    # "-GUnix Makefiles" plus our "-G Ninja", and two -G flags is exactly the
    # ambiguity that produced this.
    if recipe["build_system"] == "cmake" and cmake_generator(recipe):
        buildsystem = "cmake+ninja"
    if recipe["build_system"] == "cargo":
        workdir, cargo_package, binary = cargo_options(recipe)
        selector = f" --package {cargo_package}" if cargo_package else ""
        environment = " ".join(
            filter(None, [build_environment(recipe), "CARGO_PROFILE_RELEASE_DEBUG=1"])
        )
        prelude = "\n".join(filter(None, [prepare_commands(recipe), cargo_config_commands(recipe)]))
        prelude = "\n".join(f"\t{command}" for command in prelude.splitlines())
        if prelude:
            prelude += "\n"
        rules = (
            "#!/usr/bin/make -f\n\n%:\n\tdh $@\n\n"
            "# dh_clean deletes *.orig as patch cruft, which strips Cargo.toml.orig out\n"
            "# of every vendored crate and breaks cargo checksum verification. This\n"
            "# override MUST NOT be the last target in the file: render_deb appends the\n"
            "# recipe's install.files commands onto whatever target comes last, and when\n"
            "# #207 put this at the end, niri and kairpods installed their session files\n"
            "# at CLEAN time and shipped binary-only debs (run 30698387751).\noverride_dh_clean:\n"
            "\tdh_clean -Xvendor/\n\n"
            "# dh_auto_clean auto-detects UPSTREAM build systems: cosmic-comp ships a\n"
            "# Makefile whose clean target deletes .cargo/ and vendor/, so the first\n"
            "# staged deb build lost its offline-source config between assembly and\n"
            "# cargo (run 30714289211; reproduced in a container -- rules clean left\n"
            "# .cargo GONE). Every deb build starts from a freshly assembled tree;\n"
            "# upstream clean targets must never run.\noverride_dh_auto_clean:\n\t:\n\n"
            f"override_dh_auto_build:\n\tcd {workdir} && :\n"
            f"{prelude}\tcd {workdir} && {environment} cargo build "
            f"--release{cargo_lock_flag(recipe)}{cargo_build_flags(recipe)}{selector}\n\n"
            f"override_dh_auto_install:\n\tinstall -Dm0755 {workdir}/target/release/{binary} "
            f"debian/{recipe['name']}/usr/bin/{binary}\n\noverride_dh_dwz:\n\t:\n"
        )
    elif recipe["build_system"] == "custom":
        # Each step runs as ONE shell script, not as make recipe lines. Make
        # gives every recipe line its own shell and expands `$` itself, so the
        # inlined form lost build.environment's exports before the build ran,
        # split cargo_config's multi-line printf into unterminated quotes, and
        # turned `$PWD`/`${CFLAGS:-}` into make variables. The RPM %build and
        # the PKGBUILD build() already run each step as one shell.
        build = "\n".join(
            filter(
                None,
                [
                    prepare_commands(recipe),
                    build_environment_exports(recipe),
                    cargo_config_commands(recipe),
                    custom_commands(recipe, "build", target=target),
                ],
            )
        )
        # The staged tree is handed to the script as an absolute path, as
        # %{buildroot} and $pkgdir are on the other formats: `meson install
        # -C build` resolves a relative DESTDIR from the build directory and
        # staged everything under build/debian/tmp, where dh_install found
        # nothing.
        script_root = f'"$PWD"/{install_root}' if staged_split else install_root
        install = custom_commands(recipe, "install", script_root, target)
        step_scripts = {
            "debian/tideforge-build.sh": f"set -e\n{build}\n",
            "debian/tideforge-install.sh": f"set -e\n{install}\n",
        }
        # --buildsystem=none: the recipe's scripts own configure, build, test
        # and install. Plain "dh $@" auto-detects upstream's build system, so
        # for gtk4-layer-shell (a meson.build at the root) dh_auto_configure
        # configured a second tree with upstream's defaults, and dh_auto_test
        # then ran meson's placeholder test that fails whenever -Dtests=false.
        rules = (
            "#!/usr/bin/make -f\n\n%:\n\tdh $@ --buildsystem=none\n\n"
            "# dh_clean deletes *.orig as patch cruft, which strips Cargo.toml.orig out\n"
            "# of every vendored crate and breaks cargo checksum verification. This\n"
            "# override MUST NOT be the last target in the file: render_deb appends the\n"
            "# recipe's install.files commands onto whatever target comes last, and when\n"
            "# #207 put this at the end, niri and kairpods installed their session files\n"
            "# at CLEAN time and shipped binary-only debs (run 30698387751).\noverride_dh_clean:\n"
            "\tdh_clean -Xvendor/\n\n"
            "# dh_auto_clean auto-detects UPSTREAM build systems: cosmic-comp ships a\n"
            "# Makefile whose clean target deletes .cargo/ and vendor/, so the first\n"
            "# staged deb build lost its offline-source config between assembly and\n"
            "# cargo (run 30714289211; reproduced in a container -- rules clean left\n"
            "# .cargo GONE). Every deb build starts from a freshly assembled tree;\n"
            "# upstream clean targets must never run.\noverride_dh_auto_clean:\n\t:\n\n"
            "override_dh_auto_build:\n\tsh debian/tideforge-build.sh\n\noverride_dh_auto_install:\n"
            "\tsh debian/tideforge-install.sh\n"
        )
    elif recipe["build_system"] == "go":
        workdir = build_option(recipe, "working_directory", ".")
        binary = build_option(recipe, "binary", recipe["name"])
        package = build_option(recipe, "go_package", ".")
        prepare = prepare_commands(recipe)
        prelude = "\n".join(f"\t{command}" for command in prepare.splitlines())
        if prelude:
            prelude += "\n"
        rules = (
            "#!/usr/bin/make -f\n\n%:\n\tdh $@\n\noverride_dh_auto_build:\n"
            f"{prelude}\tcd {workdir} && "
            f"{with_build_environment(recipe, go_build_command(recipe, binary, package))}\n\n"
            "override_dh_auto_install:\n"
            f"\tinstall -Dm0755 {workdir}/{binary} debian/{recipe['name']}/usr/bin/{binary}\n\n"
            "override_dh_dwz:\n\t:\n"
        )
    elif recipe["build_system"] == "data":
        # --buildsystem=none is load-bearing. A data recipe ships files straight
        # out of the tarball, but plain "dh $@" still AUTO-DETECTS a build system
        # from whatever the upstream source happens to contain. oversteer-udev
        # ships only udev rules, yet upstream carries a meson.build, so debhelper
        # picked meson and ran dh_auto_configure — which this rule set does not
        # override — failing with "meson --version returned exit code 25". The
        # RPM path never hit this because it does not go through debhelper, so
        # the same recipe built on el10 and failed on debian/ubuntu.
        rules = (
            "#!/usr/bin/make -f\n\n%:\n\tdh $@ --buildsystem=none\n\noverride_dh_auto_build:\n\t:\n"
            "\noverride_dh_auto_install:\n\t:\n"
        )
    else:
        cmake_configure_options = (
            [cmake_options(recipe)]
            if buildsystem == "cmake+ninja"
            else [cmake_generator(recipe), cmake_options(recipe)]
        )
        options = (
            " ".join(filter(None, cmake_configure_options))
            if recipe["build_system"] == "cmake"
            else meson_options(recipe)
            if recipe["build_system"] == "meson"
            else ""
        )
        if options:
            configure = f"\noverride_dh_auto_configure:\n\tdh_auto_configure -- {options}\n"
        elif recipe["build_system"] == "autotools" and autoreconf_enabled(recipe):
            configure = (
                "\noverride_dh_auto_configure:\n\tautoreconf -fi\n"
                f"\tdh_auto_configure -- {configure_options(recipe)}\n"
            )
        elif recipe["build_system"] == "autotools" and configure_options(recipe):
            configure = (
                "\noverride_dh_auto_configure:\n"
                f"\tdh_auto_configure -- {configure_options(recipe)}\n"
            )
        else:
            configure = ""
        # #469 wired build.environment into the RPM autotools path only, so
        # libunwind's `LIBS: -lgcc_s` -- the whole reason that key exists on
        # this recipe -- was still dropped on debian and ubuntu. The deb
        # matrix builds arm64, where the same missing libgcc link produces
        # the same undefined __aarch64_cas8_acq_rel at load. Declared at file
        # scope so it covers dh_auto_configure (autoconf AC_SUBSTs LIBS into
        # the generated Makefiles) and dh_auto_build alike.
        exports = make_environment_exports(recipe)
        preamble = f"{exports}\n\n" if exports else ""
        rules = (
            f"#!/usr/bin/make -f\n\n{preamble}%:\n\tdh $@ --buildsystem={buildsystem}\n{configure}"
        )
    extra_install = "\n".join(
        filter(
            None,
            [
                install_commands(recipe, install_root, make_escape=True),
                install_directories(recipe, install_root, exclude_generated_debian=True),
            ],
        )
    )
    if extra_install:
        rules = rules.rstrip() + "\n\t" + extra_install.replace("\n", "\n\t") + "\n"
    # For native build systems debhelper auto-runs the upstream test suite via
    # dh_auto_test. Those suites routinely need a session D-Bus, a machine-id, a
    # display, or network -- none of which exist in the minimal build container
    # -- e.g. xfconf's 33 D-Bus integration tests aborted the build with "Cannot
    # spawn a message bus without a machine-id". The RPM path never runs them
    # (tideforge emits no %check), so skip them here too for RPM/DEB parity. The
    # cargo/go/data/custom branches already replace dh_auto_build/install and do
    # not auto-detect a testable build system, so they need no override.
    if recipe["build_system"] in {"meson", "cmake", "autotools", "python"}:
        rules = rules.rstrip() + "\n\noverride_dh_auto_test:\n\t:\n"
    # Delete libtool archives after staging, mirroring the rpm renderer's
    # cleanup after %make_install. A libtool build ships .la files whose
    # dependency_libs lintian flags as a policy error
    # (non-empty-dependency_libs-in-la-file — libunwind-dev carried five of
    # them), and Debian's answer is to not ship .la at all. Only autotools
    # uses libtool; the other build systems never emit them.
    if recipe["build_system"] == "autotools":
        rules = (
            rules.rstrip()
            + "\n\nexecute_after_dh_auto_install:\n\tfind debian -name '*.la' -delete\n"
        )
    changelog = (
        f"{recipe['name']} ({recipe['version']}-{recipe.get('release', 1)}) {target}; "
        "urgency=medium\n\n  * Generated from package.yaml.\n\n"
        " -- TunaOS Package Factory <packages@tunaos.org>  Thu, 01 Jan 1970 00:00:00 +0000\n"
    )
    # DEP-5 machine-readable copyright, derived from the recipe. dh_installdocs
    # installs it into every binary package, which is what clears lintian's
    # no-copyright-file error on the generated debs. The full license text
    # lives in the upstream source distribution; the recipe's SPDX identifier
    # names it.
    copyright_file = f"""Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: {recipe['name']}
Source: {recipe['source']['url']}

Files: *
Copyright: the {recipe['name']} upstream authors
License: {recipe['license']}
 See the upstream source distribution for the full license text.
"""
    rendered = {
        "debian/control": control,
        "debian/rules": rules,
        "debian/changelog": changelog,
        "debian/copyright": copyright_file,
        "debian/source/format": "3.0 (quilt)\n",
        **step_scripts,
    }
    # Tideforge's Go, Cargo, and data renderers install directly into
    # debian/<binary-package>.  A .install file would make dh_install search
    # debian/tmp for those same files and fail the package build.  Native
    # build-system packages retain .install metadata for dh_auto_install.
    #
    # debhelper's dh_auto_install only stages into debian/tmp when the source
    # produces MORE THAN ONE binary package; with a single one it installs
    # straight into debian/<that package>.  So a single-package native recipe
    # is in the same position as the direct-install renderers above, and its
    # .install file sends dh_install looking for files that are already in
    # place:
    #   dh_install: warning: Cannot find (any matches for) "usr/bin/ninja"
    #     (tried in ., debian/tmp)
    #   dh_install: error: missing files, aborting
    # ninja-build (cmake, one binary package) failed exactly this way on
    # ubuntu and debian while building fine on el10.  Split recipes such as
    # xfconf and libseat do stage through debian/tmp, so they keep their
    # .install lists to carve it up between the binary packages.
    direct_install = not staged_split and (
        recipe["build_system"] in {"cargo", "go", "data", "custom", "python"}
        or bool(recipe.get("install"))
        or len(binary_packages) == 1
    )
    if not direct_install:
        for package in binary_packages:
            rendered[f"debian/{package['name']}.install"] = (
                "\n".join(package.get("files", recipe["files"]["common"])) + "\n"
            )
    return rendered


def render_pkgbuild(recipe: dict, target: str) -> dict[str, str]:
    """Render ordinary boilerplate, or retain an explicitly owned native recipe."""
    native = native_arch_pkgbuild(recipe)
    if native is not None:
        inputs = [{"path": native["path"]}, *native["files"]]
        return {
            Path(item["path"]).name: (ROOT / item["path"]).read_bytes().decode("utf-8")
            for item in inputs
        }
    source_directory = recipe["source"].get("directory", f"{recipe['name']}-{recipe['version']}")
    makedepends = " ".join(f"'{dependency}'" for dependency in target_dependencies(recipe, target))
    depends = " ".join(
        f"'{dependency}'" for dependency in target_runtime_dependencies(recipe, target)
    )
    provides = " ".join(f"'{dependency}'" for dependency in provides_entries(recipe))
    native_metadata = "\n".join(
        f"{key}=({' '.join(shlex.quote(value) for value in values)})"
        for key, values in arch_metadata(recipe).items()
    )
    script = arch_install_script(recipe)
    if script:
        native_metadata += f"\ninstall={shlex.quote(script[0])}"
    sources = source_entries(recipe, target)
    source = recipe["source"]["url"]
    if recipe["build_system"] == "cargo":
        workdir, cargo_package, binary = cargo_options(recipe)
        selector = f" --package {cargo_package}" if cargo_package else ""
        environment = " ".join(
            filter(None, [build_environment(recipe), "CARGO_PROFILE_RELEASE_DEBUG=1"])
        )
        prelude = "\n  ".join(
            filter(None, [prepare_commands(recipe), cargo_config_commands(recipe)])
        )
        # Arch's makepkg enables LTO by default. A Rust crate that compiles C via
        # the cc crate (niri's libspa-sys PipeWire bindings, for example) then
        # emits pure thin-LTO bitcode whose wrapper symbols vanish at the final
        # ld.lld Rust link ("undefined symbol: spa_pod_object_find_prop_libspa_rs").
        # Emitting fat LTO objects keeps real machine code beside the bitcode so
        # those symbols resolve. Inert for pure-Rust crates. Arch's own niri
        # PKGBUILD applies the identical flag.
        cflags = "CFLAGS+=(' -ffat-lto-objects')"
        build = (
            f"cd {workdir}\n  {prelude + chr(10) + '  ' if prelude else ''}{cflags}\n"
            f"  {environment} cargo build "
            f"--release{cargo_lock_flag(recipe)}{cargo_build_flags(recipe)}{selector}"
        )
        install = f"install -Dm0755 {workdir}/target/release/{binary} \"$pkgdir/usr/bin/{binary}\""
    elif recipe["build_system"] == "go":
        workdir = build_option(recipe, "working_directory", ".")
        binary = build_option(recipe, "binary", recipe["name"])
        package = build_option(recipe, "go_package", ".")
        prepare = prepare_commands(recipe)
        build = (
            f"{prepare + chr(10) if prepare else ''}cd {workdir}\n"
            f"  {with_build_environment(recipe, go_build_command(recipe, binary, package))}"
        )
        install = f"install -Dm0755 {workdir}/{binary} \"$pkgdir/usr/bin/{binary}\""
    elif recipe["build_system"] == "data":
        build = ":"
        install = ":"
    elif recipe["build_system"] == "python":
        build = "python -m build --wheel --no-isolation"
        install = 'python -m installer --destdir="$pkgdir" dist/*.whl'
    elif recipe["build_system"] == "custom":
        build = "\n  ".join(
            filter(
                None,
                [
                    prepare_commands(recipe),
                    build_environment_exports(recipe),
                    cargo_config_commands(recipe),
                    custom_commands(recipe, "build", target=target),
                ],
            )
        )
        install = custom_commands(recipe, "install", "$pkgdir", target)
    elif recipe["build_system"] == "meson":
        build = f"arch-meson build {meson_options(recipe)}\n  meson compile -C build".rstrip()
        install = "DESTDIR=\"$pkgdir\" meson install -C build"
    elif recipe["build_system"] == "autotools":
        # Same gap as the deb path: #469 exported build.environment before
        # %configure in the spec, but a PKGBUILD's build() reached ./configure
        # with the recipe's declared LIBS still missing. build() is a plain
        # bash function, so ordinary shell exports are enough here.
        prefix = "".join(f"{line}\n  " for line in build_environment_exports(recipe).splitlines())
        prefix += "autoreconf -fi\n  " if autoreconf_enabled(recipe) else ""
        build = f"{prefix}./configure --prefix=/usr {configure_options(recipe)}\n  make".rstrip()
        install = "make DESTDIR=\"$pkgdir\" install"
    else:
        options = " ".join(filter(None, [cmake_generator(recipe), cmake_options(recipe)]))
        build = (
            f"cmake -B build -S . -DCMAKE_INSTALL_PREFIX=/usr {options}\n  cmake --build build"
        ).rstrip()
        install = "DESTDIR=\"$pkgdir\" cmake --install build"
    extra_install = "\n".join(
        filter(None, [install_commands(recipe, "$pkgdir"), install_directories(recipe, "$pkgdir")])
    )
    if extra_install:
        install = f"{install}\n  {extra_install.replace(chr(10), chr(10) + '  ')}"
    source_lines = "\n".join(
        f"  '{source_filename(item, index)}::{item['url']}'" for index, item in enumerate(sources)
    )
    checksum_lines = "\n".join(f"  '{item['sha256']}'" for item in sources)
    auxiliary_prepare = "\n  ".join(
        (
            f"mkdir -p {shlex.quote(item['destination'])}\n"
            f"  tar --extract --file \"$srcdir/{source_filename(item, index)}\" "
            f"--strip-components={item.get('strip_components', 1)} --directory "
            f"{shlex.quote(item['destination'])}"
            if item.get("extract", True)
            else (
                f"install -Dm0644 \"$srcdir/{source_filename(item, index)}\" "
                f"{shlex.quote(item['destination'])}"
            )
        )
        for index, item in enumerate(sources[1:], start=1)
    )
    pkgbuild = f"""# Generated by Tideforge; target-specific dependencies remain in package.yaml.
pkgname={recipe['name']}
pkgver={pacman_version(recipe['version'])}
pkgrel={recipe.get('release', 1)}
pkgdesc={recipe['summary']!r}
arch=('x86_64' 'aarch64')
url={source!r}
license=({recipe['license']!r})
makedepends=({makedepends})
depends=({depends})
provides=({provides})
{native_metadata}
source=(
{source_lines}
)
sha256sums=(
{checksum_lines}
)

build() {{
  cd \"$srcdir/{source_directory}\"
  {auxiliary_prepare}
  {build}
}}

package() {{
  cd \"$srcdir/{source_directory}\"
  {install}
}}
"""
    files = {"PKGBUILD": pkgbuild}
    if script:
        files[script[0]] = script[1]
    return files


GENTOO_REPO_NAME = "tunaos"
# Directories Portage compresses at install time (FEATURES=docompress). A path
# a recipe lists under files.common must stay at that exact path, as on every
# other format, so the ones under these get `docompress -x`.
GENTOO_DOCOMPRESS_DIRS = ("usr/share/doc/", "usr/share/man/", "usr/share/info/")


def ebuild_string(value: str) -> str:
    """A value for a double-quoted ebuild variable, with no expansion."""
    return re.sub(r'(["\\$`])', r"\\\1", value)


def ebuild_list(values: list[str]) -> str:
    return "".join(f"\n\t{value}" for value in values) + ("\n" if values else "")


def render_ebuild(recipe: dict, target: str) -> dict[str, str]:
    """Render a one-package Gentoo overlay: the ebuild plus the repo skeleton.

    Only `build_system: custom` is supported, which is what tuna-desktop (the
    one recipe targeting Gentoo) uses; other build systems fail rather than
    render an ebuild nothing has exercised. The recipe's own build and install
    commands run unchanged, as in the PKGBUILD renderer. A recipe that needs
    the `rust` capability inherits cargo.eclass: its RUST_DEPEND is the Gentoo
    spelling of that capability (any rust or rust-bin slot at or above
    build.rust_version, which becomes RUST_MIN_VER), rust_pkg_setup puts that
    slot's cargo first on PATH, and the build runs under cargo_env (Gentoo's
    CC, linker and LDFLAGS). `provides` has no Gentoo equivalent and is not
    rendered.
    """
    if recipe["build_system"] != "custom":
        fail(f"{target}: the ebuild renderer supports build_system: custom only")
    name = recipe["name"]
    category = gentoo_category(recipe)
    pf = gentoo_pf(recipe)
    license_name = GENTOO_LICENSES.get(str(recipe["license"]))
    if not license_name:
        fail(f"license {recipe['license']!r} has no Gentoo license mapping in GENTOO_LICENSES")
    capabilities = recipe.get("dependencies", {}).get("build", {}).get("capabilities", [])
    uses_cargo = "rust" in capabilities
    minimum_rust = rust_version(recipe)
    if minimum_rust and not uses_cargo:
        fail("build.rust_version is set but the recipe does not need the rust capability")
    sources = source_entries(recipe, target)
    source_url = recipe["source"]["url"]
    github = re.match(r"https://github\.com/[^/]+/[^/]+", source_url)
    homepage = github.group(0) if github else source_url
    source_directory = recipe["source"].get("directory", f"{name}-{recipe['version']}")
    workdir = "${WORKDIR}" if source_directory == "." else f"${{WORKDIR}}/{source_directory}"
    src_uri = ebuild_list([
        f"{item['url']} -> {gentoo_distfile(recipe, item, index)}"
        for index, item in enumerate(sources)
    ])
    unpack_lines = [f'unpack {shlex.quote(gentoo_distfile(recipe, sources[0], 0))}']
    if len(sources) > 1:
        unpack_lines.append('cd "${S}" || die')
    for index, item in enumerate(sources[1:], start=1):
        destination = shlex.quote(item["destination"])
        distfile = f'"${{DISTDIR}}"/{shlex.quote(gentoo_distfile(recipe, item, index))}'
        if item.get("extract", True):
            unpack_lines.append(f"mkdir -p {destination} || die")
            unpack_lines.append(
                f"tar --extract --file {distfile}"
                f" --strip-components={item.get('strip_components', 1)}"
                f" --directory {destination} || die"
            )
        else:
            unpack_lines.append(f"install -Dm0644 {distfile} {destination} || die")
    if uses_cargo:
        unpack_lines.append("cargo_gen_config")
    build = "\n".join(filter(None, [
        prepare_commands(recipe),
        build_environment_exports(recipe),
        cargo_config_commands(recipe),
        custom_commands(recipe, "build", target=target),
    ]))
    install = "\n".join(filter(None, [
        custom_commands(recipe, "install", "${D}", target),
        install_commands(recipe, "${D}"),
        install_directories(recipe, "${D}"),
    ]))
    for script in (build, install):
        if re.search(r"^TIDEFORGE_EOF$", script, re.MULTILINE):
            fail("a build or install command collides with the ebuild heredoc delimiter")
    keep_uncompressed = [
        f"/{path.lstrip('/')}"
        for path in recipe["files"]["common"]
        if path.lstrip("/").startswith(GENTOO_DOCOMPRESS_DIRS)
    ]
    keywords = " ".join(sorted(load_targets()[target]["architectures"]))
    runner = "cargo_env bash" if uses_cargo else "bash"
    rust_lines = f'RUST_MIN_VER="{minimum_rust}"\n' if minimum_rust else ""
    inherit_line = "inherit cargo\n\n" if uses_cargo else ""
    docompress = f"\n\tdocompress -x {' '.join(keep_uncompressed)}" if keep_uncompressed else ""
    unpack_body = "\n\t".join(unpack_lines)
    ebuild = f"""# Generated by Tideforge from packages/{name}/package.yaml.
# Edit the recipe, not this file.

EAPI=8

{rust_lines}{inherit_line}DESCRIPTION="{ebuild_string(recipe['summary'])}"
HOMEPAGE="{homepage}"
SRC_URI="{src_uri}"
S="{workdir}"

LICENSE="{license_name}"
SLOT="0"
KEYWORDS="{keywords}"
# The sources are pinned release assets, not mirrored on Gentoo's distfiles.
RESTRICT="mirror"

RDEPEND="{ebuild_list(target_runtime_dependencies(recipe, target))}"
DEPEND="${{RDEPEND}}"
BDEPEND="{ebuild_list(target_dependencies(recipe, target))}"

src_unpack() {{
	{unpack_body}
}}

src_configure() {{
	:
}}

src_compile() {{
	{runner} -euo pipefail <<'TIDEFORGE_EOF' || die "build commands failed"
{build}
TIDEFORGE_EOF
}}

src_test() {{
	:
}}

src_install() {{
	env D="${{D}}" bash -euo pipefail <<'TIDEFORGE_EOF' || die "install commands failed"
{install}
TIDEFORGE_EOF{docompress}
}}
"""
    return {
        "profiles/repo_name": f"{GENTOO_REPO_NAME}\n",
        "metadata/layout.conf": "masters = gentoo\nthin-manifests = true\nsign-manifests = false\n",
        f"{category}/{name}/{pf}.ebuild": ebuild,
    }


def render(recipe: dict, target: str) -> dict[str, str]:
    recipe = target_recipe(recipe, target)
    target_data = load_targets()[target]
    if target_data["format"] == "rpm":
        return render_rpm(recipe, target)
    if target_data["format"] == "deb":
        return render_deb(recipe, target)
    if target_data["format"] == "pkg.tar.zst":
        return render_pkgbuild(recipe, target)
    if target_data["format"] == "gpkg":
        return render_ebuild(recipe, target)
    fail(f"{target}: renderer for {target_data['format']} is scaffold-only")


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
