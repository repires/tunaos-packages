"""Tideforge rpm (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import copy, json, re, shlex
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    ROOT,
    fail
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
    debug_package_enabled,
    go_build_command,
    install_commands,
    install_directories,
    meson_options,
    prepare_commands,
    target_recipe,
    with_build_environment
)
from tideforge_recipe import (
    provides_entries,
    rpm_source_field,
    source_entries,
    target_dependencies,
    target_runtime_dependencies
)

__all__ = ['rpm_build_lines', 'ships_a_shared_library', 'rpm_ldconfig_scriptlets', 'rpm_subpackage_block', 'alma_compiler_recipe_guard', 'render_rpm']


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
