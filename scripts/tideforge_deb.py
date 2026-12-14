"""Tideforge deb (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    ROOT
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
    make_environment_exports,
    meson_options,
    prepare_commands,
    with_build_environment
)
from tideforge_recipe import (
    provides_entries,
    target_dependencies,
    target_runtime_dependencies
)
from tideforge_validate import (
    native_deb_source,
    upstream_deb_packaging
)

__all__ = ['render_deb']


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
