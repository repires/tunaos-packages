"""Validate the Debian 13 (trixie) COSMIC Wave-1 recipes, capabilities, and queue."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import tideforge  # noqa: E402

WAVE_ONE = (
    "pop-icon-theme",
    "pop-launcher",
    "cosmic-bg",
    "cosmic-idle",
    "cosmic-notifications",
    "cosmic-osd",
    "cosmic-panel",
    "cosmic-randr",
    "cosmic-settings-daemon",
    "cosmic-settings",
    "cosmic-greeter",
    "xdg-desktop-portal-cosmic",
    "cosmic-app-library",
    "cosmic-applets",
    "cosmic-files",
    "cosmic-screenshot",
    "cosmic-term",
    "cosmic-wallpapers",
    "cosmic-workspaces",
    "cosmic-initial-setup",
    "cosmic-osk",
)

ALL_COSMIC_ROOTS = {
    *WAVE_ONE,
    "cosmic-icon-theme",
    "cosmic-comp",
    "cosmic-launcher",
    "cosmic-session",
}

REQUIRED_TRIXIE_CAPABILITIES = {
    "rust": ["rustc-web", "cargo-web"],
    "c-compiler": ["build-essential"],
    "cpp-compiler": ["g++"],
    "pkg-config": ["pkg-config"],
    "cmake": ["cmake"],
    "ninja": ["ninja-build"],
    "wayland-dev": ["libwayland-dev"],
    "libxkbcommon-dev": ["libxkbcommon-dev"],
    "libinput-dev": ["libinput-dev"],
    "pipewire-dev": ["libpipewire-0.3-dev"],
    "gbm-dev": ["libgbm-dev"],
    "pixman-dev": ["libpixman-1-dev"],
    "dav1d-dev": ["libdav1d-dev"],
    "libdisplay-info-dev": ["libdisplay-info-dev"],
    "gettext": ["gettext"],
    "dbus": ["dbus"],
    "dbus-dev": ["libdbus-1-dev"],
    "bluez": ["bluez"],
    "bluez-dev": ["libbluetooth-dev"],
    "lmdb-dev": ["liblmdb-dev"],
    "lmdb": ["liblmdb0"],
    "pam-dev": ["libpam0g-dev"],
    "flatpak": ["flatpak"],
}


def _load_recipe(name: str) -> dict:
    return tideforge.load_yaml(ROOT / "packages" / name / "package.yaml")


def test_trixie_desktop_capabilities_resolve_to_trixie_names() -> None:
    """Every desktop build capability maps cleanly on trixie with rustc-web/cargo-web."""
    catalog = tideforge.load_dependency_catalog()
    for capability, expected in REQUIRED_TRIXIE_CAPABILITIES.items():
        assert catalog[capability]["trixie"] == expected


def test_cosmic_queue_declares_trixie_with_wave_one_roots() -> None:
    """The COSMIC target queue declares a trixie queue covering all 21 Wave-1 roots."""
    queues = yaml.safe_load((ROOT / "manifests" / "target-queues" / "cosmic.yaml").read_text())["queues"]
    trixie = queues["trixie"]
    assert trixie["format"] == "deb"
    assert trixie["implementation"] == "tideforge-debian"
    assert trixie["suite"] == "trixie"
    assert set(trixie["roots"]) == set(WAVE_ONE)
    assert len(trixie["roots"]) == 21
    assert {"container-build", "apt-stage-install", "greetd-login", "cosmic-session-smoke"} <= set(
        trixie["gates"]
    )


def test_wave_one_recipes_validate_render_and_avoid_bare_cargo_on_trixie() -> None:
    """Wave-1 COSMIC recipes validate, render trixie metadata, and have no cross-cell deps."""
    for name in WAVE_ONE:
        recipe = _load_recipe(name)
        assert "trixie" in recipe["targets"], name
        tideforge.validate(recipe, "trixie")
        rendered = tideforge.render_deb(recipe, "trixie")
        assert f"({recipe['version']}-{recipe.get('release', 1)}) trixie;" in rendered["debian/changelog"]
        build_deps = tideforge.target_dependencies(recipe, "trixie")
        runtime_deps = tideforge.target_runtime_dependencies(recipe, "trixie")
        assert "cargo" not in build_deps, name
        assert "rustc" not in build_deps, name
        capabilities = (recipe.get("dependencies") or {}).get("build", {}).get("capabilities", [])
        if "rust" in capabilities:
            assert "rustc-web" in build_deps, name
            assert "cargo-web" in build_deps, name
        cross_cell = {dep.split()[0] for dep in build_deps + runtime_deps} & ALL_COSMIC_ROOTS
        assert not cross_cell, f"{name} must not depend on unpublished COSMIC cells: {sorted(cross_cell)}"


def test_deb_publish_planner_plans_trixie_cosmic_wave_one_for_both_arches() -> None:
    """plan-deb-publish.py plans all 21 Wave-1 recipes on debian-trixie for amd64 and arm64."""
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "plan-deb-publish.py"),
            "--packages",
            ",".join(WAVE_ONE),
            "--distros",
            "debian-trixie",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(result.stdout)
    assert plan["distros"] == ["debian-trixie"]
    assert plan["arches"] == ["amd64", "arm64"]
    assert plan["count"] == len(WAVE_ONE) * 2
    assert plan["verify_count"] == 2


def test_probe_target_dependencies_supports_trixie_dry_run() -> None:
    """probe-target-dependencies.py resolves trixie capabilities and debian:trixie image."""
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "probe-target-dependencies.py"),
            str(ROOT / "packages" / "cosmic-panel" / "package.yaml"),
            "--target",
            "trixie",
            "--dry-run",
            "--json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    report = json.loads(result.stdout)["trixie"]
    assert report["status"] == "not-run"
    assert report["image"] == "docker.io/library/debian:trixie"
    assert {"rustc-web", "cargo-web", "pkg-config", "libwayland-dev", "libxkbcommon-dev"} <= set(
        report["dependencies"]
    )
