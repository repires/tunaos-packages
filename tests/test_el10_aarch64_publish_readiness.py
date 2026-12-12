"""EL10 aarch64 publish readiness for gnome50 and xfce (#1251).

publish-build-chain-rpms.yml refuses to publish any prefix absent from
workers/wrangler.toml's GHCR_ROUTES, and mock configs must declare their own
family index so skipped NVRs resolve. In addition, EL10's rustc 1.100.0 broke
mozjs140 target detection for *-redhat-linux-gnu on both arches (blocking gjs
and gnome-shell in run 47644560925).
"""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
BUILDS = ROOT / "manifests" / "package-builds.yaml"

spec = importlib.util.spec_from_file_location("mirror", ROOT / "scripts" / "ghcr_repo_mirror.py")
mirror = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mirror)


def _cells() -> dict[str, dict]:
    doc = yaml.safe_load(BUILDS.read_text(encoding="utf-8"))
    return {c["id"]: c for c in doc["native_builds"] if isinstance(c, dict)}


@pytest.mark.parametrize(
    ("cell_id", "expected_route"),
    [
        ("gnome50-el10-aarch64", "tuna-os/tunaos-repo/gnome50-10-stream-aarch64:current"),
        ("xfce-el10-aarch64", "tuna-os/tunaos-repo/xfce-10-stream-aarch64:current"),
    ],
)
def test_el10_aarch64_build_chain_prefixes_have_ghcr_routes(cell_id: str, expected_route: str) -> None:
    cell = _cells()[cell_id]
    assert mirror.route(cell["r2_path"]) == expected_route


def test_gnome50_el10_aarch64_uses_dedicated_mock_config_with_own_index() -> None:
    cell = _cells()["gnome50-el10-aarch64"]
    assert cell["mock_config"] == "centos-stream-10-ci-gnome50-aarch64"
    cfg = ROOT / "mock" / f"{cell['mock_config']}.cfg"
    text = cfg.read_text(encoding="utf-8")
    ast.parse(text)
    assert "epel-10-aarch64.cfg" in text
    assert "config_opts['root'] = 'centos-stream-10-ci-gnome50-aarch64'" in text
    assert "https://repo.tunaos.org/gnome50/10-stream-aarch64/" in text
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "x86_64" not in code
    assert "copr" not in code.lower()


def test_xfce_el10_aarch64_mock_config_declares_its_published_index() -> None:
    cell = _cells()["xfce-el10-aarch64"]
    cfg = ROOT / "mock" / f"{cell['mock_config']}.cfg"
    text = cfg.read_text(encoding="utf-8")
    ast.parse(text)
    assert "https://repo.tunaos.org/xfce/10-stream-aarch64/" in text


def test_mozjs140_carries_rust_configure_target_detection_fix() -> None:
    spec_text = (ROOT / "src" / "deps" / "mozjs140" / "mozjs140.spec").read_text(encoding="utf-8")
    patch_file = ROOT / "src" / "deps" / "mozjs140" / "rust-configure.patch"
    assert "Version:        140.17.0" in spec_text
    assert "Patch21:        rust-configure.patch" in spec_text
    assert patch_file.is_file()
    assert "build/moz.configure/rust.configure" in patch_file.read_text(encoding="utf-8")
