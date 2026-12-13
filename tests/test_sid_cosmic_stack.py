"""Pin the Debian Sid COSMIC session queue and recipe build/packaging fixes (#1270)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import tideforge  # noqa: E402

ALL_COSMIC_ROOTS = [
    "pop-icon-theme",
    "cosmic-icon-theme",
    "cosmic-bg",
    "cosmic-comp",
    "cosmic-idle",
    "cosmic-notifications",
    "cosmic-osd",
    "cosmic-panel",
    "cosmic-randr",
    "cosmic-settings-daemon",
    "cosmic-session",
    "cosmic-settings",
    "cosmic-greeter",
    "xdg-desktop-portal-cosmic",
    "cosmic-app-library",
    "cosmic-applets",
    "cosmic-files",
    "cosmic-launcher",
    "cosmic-screenshot",
    "cosmic-term",
    "cosmic-wallpapers",
    "cosmic-workspaces",
    "cosmic-initial-setup",
    "cosmic-osk",
    "pop-launcher",
]

LEAF_RUST_WITH_PKG_CONFIG = [
    "cosmic-app-library",
    "cosmic-applets",
    "cosmic-bg",
    "cosmic-files",
    "cosmic-greeter",
    "cosmic-idle",
    "cosmic-initial-setup",
    "cosmic-notifications",
    "cosmic-osd",
    "cosmic-osk",
    "cosmic-panel",
    "cosmic-randr",
    "cosmic-settings",
    "cosmic-settings-daemon",
    "cosmic-term",
    "cosmic-workspaces",
    "pop-launcher",
    "xdg-desktop-portal-cosmic",
]


def _load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_cosmic_debian_queue_uses_the_debian_target_suite() -> None:
    factory = _load(ROOT / "manifests" / "package-factory.yaml")
    queues = _load(ROOT / "manifests" / "target-queues" / "cosmic.yaml")["queues"]
    debian_target = factory["targets"]["debian"]
    debian_queue = queues["debian"]

    assert debian_target["suites"] == [debian_queue["suite"]]
    assert debian_queue["suite"] == "sid"
    assert set(debian_queue["roots"]) == set(ALL_COSMIC_ROOTS)
    assert len(debian_queue["roots"]) == 25
    assert {"container-build", "apt-stage-install", "greetd-login", "cosmic-session-smoke"} <= set(
        debian_queue["gates"]
    )


def test_all_cosmic_sid_recipes_validate_and_render() -> None:
    for name in ALL_COSMIC_ROOTS:
        recipe = tideforge.load_yaml(ROOT / "packages" / name / "package.yaml")
        assert "debian" in recipe["targets"], name
        tideforge.validate(recipe, "debian")
        rendered = tideforge.render_deb(recipe, "debian")
        assert f"({recipe['version']}-{recipe.get('release', 1)}) debian;" in rendered["debian/changelog"]


def test_cosmic_icon_theme_provides_cosmic_icons_on_debian() -> None:
    recipe = tideforge.load_yaml(ROOT / "packages" / "cosmic-icon-theme" / "package.yaml")
    assert "cosmic-icons" in recipe.get("provides", [])
    control = tideforge.render_deb(recipe, "debian")["debian/control"]
    assert "Provides: cosmic-icons" in control
    assert "pop-icon-theme" in tideforge.target_runtime_dependencies(recipe, "debian")


def test_leaf_rust_cosmic_recipes_include_pkg_config_for_debian() -> None:
    cosmic_set = set(ALL_COSMIC_ROOTS)
    for name in [*LEAF_RUST_WITH_PKG_CONFIG, "cosmic-comp"]:
        recipe = tideforge.load_yaml(ROOT / "packages" / name / "package.yaml")
        bdeps = tideforge.target_dependencies(recipe, "debian")
        assert "pkg-config" in bdeps, name
        if name != "cosmic-comp":
            rdeps = tideforge.target_runtime_dependencies(recipe, "debian")
            cross_cell = {dep.split()[0] for dep in rdeps} & cosmic_set
            assert not cross_cell, f"{name} must stay a leaf on debian: {sorted(cross_cell)}"


def test_cosmic_wallpapers_build_step_does_not_install_with_empty_destdir() -> None:
    recipe = tideforge.load_yaml(ROOT / "packages" / "cosmic-wallpapers" / "package.yaml")
    rendered = tideforge.render_deb(recipe, "debian")
    assert "DESTDIR=" not in rendered["debian/tideforge-build.sh"]
    assert "DESTDIR=debian/cosmic-wallpapers" in rendered["debian/tideforge-install.sh"]


def test_cosmic_greeter_stages_payloads_outside_cleared_debian_dir() -> None:
    recipe = tideforge.load_yaml(ROOT / "packages" / "cosmic-greeter" / "package.yaml")
    rendered = tideforge.render_deb(recipe, "debian")
    assert "debian/cosmic-greeter." not in rendered["debian/tideforge-build.sh"]
    assert "debian/cosmic-greeter." not in rendered["debian/tideforge-install.sh"]
    staged = {
        entry["destination"]: entry
        for entry in recipe.get("sources", [])
        if str(entry.get("destination", "")).startswith("packaging/")
    }
    expected = {
        "packaging/cosmic-greeter.sysusers",
        "packaging/cosmic-greeter.tmpfiles",
        "packaging/cosmic-greeter.service",
        "packaging/cosmic-greeter-daemon.service",
        "packaging/cosmic-greeter.pam",
    }
    assert set(staged) == expected
    assert all(entry.get("extract") is False for entry in staged.values())


def test_deb_publish_planner_plans_all_25_cosmic_roots_on_debian_sid() -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "plan-deb-publish.py"),
            "--packages",
            ",".join(ALL_COSMIC_ROOTS),
            "--distros",
            "debian-sid",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    plan = json.loads(result.stdout)
    assert plan["distros"] == ["debian-sid"]
    assert plan["arches"] == ["amd64", "arm64"]
    assert plan["count"] == len(ALL_COSMIC_ROOTS) * 2
    assert plan["verify_count"] == 2
