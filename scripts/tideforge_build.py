"""Tideforge build (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import copy, re, shlex
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    fail,
    load_targets
)

__all__ = ['generated_file_content_argument', 'install_commands', 'install_directories', 'build_option', 'cmake_options', 'meson_options', 'cmake_generator', 'debug_package_enabled', 'autoreconf_enabled', 'configure_options', 'cargo_options', 'cargo_lock_flag', 'cargo_build_flags', 'cargo_config_commands', 'prepare_commands', 'custom_commands', 'target_custom_commands', 'go_options', 'go_module_mode', 'go_build_command', 'with_build_environment', 'build_environment', 'build_environment_exports', 'target_recipe', 'make_environment_exports']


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
