"""Validate the Debian 13 (trixie) Niri, xwayland-satellite, and Wave-1 DMS recipes."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import tideforge  # noqa: E402

WAVE_ONE = ("niri", "xwayland-satellite", "cpptrace-devel", "dgop", "danksearch")


def _load_recipe(name: str) -> dict:
    return tideforge.load_yaml(ROOT / "packages" / name / "package.yaml")


def test_wave_one_recipes_validate_and_render_for_trixie() -> None:
    """Every Wave-1 recipe validates and renders clean Debian trixie packaging."""
    for name in WAVE_ONE:
        recipe = _load_recipe(name)
        assert "trixie" in recipe["targets"], name
        tideforge.validate(recipe, "trixie")
        rendered = tideforge.render_deb(recipe, "trixie")
        assert f"({recipe['version']}-{recipe.get('release', 1)}) trixie;" in rendered[
            "debian/changelog"
        ]


def test_niri_trixie_maps_rust_capability_and_session_contract() -> None:
    """niri uses trixie's rustc-web/cargo-web toolchain, libseat1, and session smoke."""
    recipe = _load_recipe("niri")
    build_deps = tideforge.target_dependencies(recipe, "trixie")
    assert "rustc-web" in build_deps
    assert "cargo-web" in build_deps
    assert "libseat-dev" in build_deps
    assert "libdisplay-info-dev" in build_deps
    assert "libseat1" in tideforge.target_runtime_dependencies(recipe, "trixie")
    control = tideforge.render_deb(recipe, "trixie")["debian/control"]
    assert "rustc-web" in control
    assert "cargo-web" in control
    assert "libseat1" in control


def test_xwayland_satellite_trixie_contract() -> None:
    """xwayland-satellite enables systemd notify, depends on xwayland, and uses valid CLI flags."""
    recipe = _load_recipe("xwayland-satellite")
    build_deps = tideforge.target_dependencies(recipe, "trixie")
    assert {"rustc-web", "cargo-web", "libxcb1-dev", "libxcb-cursor-dev"} <= set(build_deps)
    assert tideforge.target_runtime_dependencies(recipe, "trixie") == ["xwayland"]
    rules = tideforge.render_deb(recipe, "trixie")["debian/rules"]
    assert "--features systemd" in rules
    smoke = tideforge.verify_metadata(recipe, "trixie")["smoke"]
    assert "-version" in smoke
    assert "--test-listenfd-support" in smoke
    assert "--help" not in smoke


def test_cpptrace_trixie_verifies_under_libcpptrace_dev() -> None:
    """cpptrace-devel emits libcpptrace-dev on deb and must verify under that name on trixie."""
    recipe = _load_recipe("cpptrace-devel")
    assert tideforge.verify_metadata(recipe, "trixie")["install_name"] == "libcpptrace-dev"


def test_go_capability_resolves_for_trixie_recipes() -> None:
    """dgop and danksearch resolve the go capability to golang-go on trixie."""
    for name in ("dgop", "danksearch"):
        recipe = _load_recipe(name)
        assert tideforge.target_dependencies(recipe, "trixie") == ["golang-go"]


def test_deb_publish_planner_plans_trixie_wave_one_for_both_arches() -> None:
    """plan-deb-publish.py resolves debian-trixie to trixie on amd64 and arm64."""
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
    install_names = {row["package"]: row["install_name"] for row in plan["matrix"]["include"]}
    assert install_names["cpptrace-devel"] == "libcpptrace-dev"
    assert install_names["xwayland-satellite"] == "xwayland-satellite"
    assert install_names["niri"] == "niri"
