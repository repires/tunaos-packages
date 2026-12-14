"""Tideforge arch (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import shlex
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    ROOT,
    pacman_version,
    source_filename
)
from tideforge_build import (
    autoreconf_enabled,
    build_environment,
    build_environment_exports,
    build_option,
    cargo_build_flags,
    cargo_config_commands,
    cargo_lock_flag,
    cargo_options,
    cmake_generator,
    cmake_options,
    configure_options,
    custom_commands,
    go_build_command,
    install_commands,
    install_directories,
    meson_options,
    prepare_commands,
    with_build_environment
)
from tideforge_recipe import (
    provides_entries,
    source_entries,
    target_dependencies,
    target_runtime_dependencies
)
from tideforge_validate import (
    arch_install_script,
    arch_metadata,
    native_arch_pkgbuild
)

__all__ = ['render_pkgbuild']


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
