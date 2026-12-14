"""Tideforge gentoo (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import re, shlex
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    GENTOO_DOCOMPRESS_DIRS,
    GENTOO_REPO_NAME,
    GENTOO_LICENSES,
    fail,
    gentoo_category,
    gentoo_distfile,
    gentoo_pf,
    load_targets,
    rust_version
)
from tideforge_build import (
    build_environment_exports,
    cargo_config_commands,
    custom_commands,
    install_commands,
    install_directories,
    prepare_commands
)
from tideforge_recipe import (
    source_entries,
    target_dependencies,
    target_runtime_dependencies
)

__all__ = ['ebuild_string', 'ebuild_list', 'render_ebuild']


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
