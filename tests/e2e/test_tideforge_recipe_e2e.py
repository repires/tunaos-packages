"""End-to-end tests for Tideforge recipe validation, planning, and rendering."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
TIDEFORGE = ROOT / "scripts" / "tideforge.py"


def _run_tideforge(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TIDEFORGE), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_greetd_recipe_multi_format_e2e(tmp_path: Path) -> None:
    """Validate, plan, verify, and render packages/greetd/package.yaml across formats."""
    recipe = "packages/greetd/package.yaml"

    validated = _run_tideforge("validate", recipe)
    assert validated.returncode == 0, validated.stderr
    assert f"{recipe}: valid" in validated.stdout

    smoke = _run_tideforge("verify", recipe, "--target", "el10", "--field", "smoke")
    assert smoke.returncode == 0, smoke.stderr
    assert smoke.stdout.strip() == "greetd --help"

    expected_formats = {
        "el10": "rpm",
        "ubuntu": "deb",
        "arch": "pkg.tar.zst",
    }
    for target, expected_format in expected_formats.items():
        planned = _run_tideforge("plan", recipe, "--target", target)
        assert planned.returncode == 0, planned.stderr
        plan_data = json.loads(planned.stdout)
        assert plan_data["package"] == "greetd"
        assert plan_data["target"] == target
        assert plan_data["format"] == expected_format

    rpm_out = tmp_path / "rpm"
    rpm_res = _run_tideforge("render", recipe, "--target", "el10", "--output", str(rpm_out))
    assert rpm_res.returncode == 0, rpm_res.stderr
    spec_text = (rpm_out / "greetd.spec").read_text(encoding="utf-8")
    assert "Name:           greetd" in spec_text
    assert "Version:        0.10.3" in spec_text
    assert "greetd.service" in spec_text

    deb_out = tmp_path / "deb"
    deb_res = _run_tideforge("render", recipe, "--target", "ubuntu", "--output", str(deb_out))
    assert deb_res.returncode == 0, deb_res.stderr
    assert (deb_out / "debian" / "control").is_file()
    assert (deb_out / "debian" / "changelog").is_file()
    assert (deb_out / "debian" / "source" / "format").is_file()
    rules = deb_out / "debian" / "rules"
    assert rules.is_file()
    assert rules.stat().st_mode & stat.S_IXUSR

    arch_out = tmp_path / "arch"
    arch_res = _run_tideforge("render", recipe, "--target", "arch", "--output", str(arch_out))
    assert arch_res.returncode == 0, arch_res.stderr
    pkgbuild = (arch_out / "PKGBUILD").read_text(encoding="utf-8")
    assert "pkgname=greetd" in pkgbuild
    assert "pkgver=0.10.3" in pkgbuild
    assert "sha256sums=(" in pkgbuild


def test_synthetic_recipe_gentoo_and_invalid_input_e2e(tmp_path: Path) -> None:
    """Render a Gentoo ebuild end-to-end and verify invalid recipes fail closed."""
    recipe_path = tmp_path / "hello-e2e.yaml"
    recipe = {
        "schema": 1,
        "name": "hello-e2e",
        "version": "1.2.3",
        "release": 1,
        "summary": "E2E test recipe",
        "description": "Synthetic recipe for Tideforge E2E coverage.",
        "license": "Apache-2.0",
        "source": {
            "url": "https://example.invalid/hello-e2e-1.2.3.tar.gz",
            "sha256": "a" * 64,
        },
        "build_system": "custom",
        "build": {"commands": ["true"]},
        "install": {"commands": ["true"]},
        "files": {"common": ["usr/bin/hello-e2e"]},
        "outputs": {"gpkg": {"category": "app-misc"}},
        "targets": ["gentoo"],
    }
    recipe_path.write_text(yaml.safe_dump(recipe, sort_keys=False), encoding="utf-8")

    gentoo_out = tmp_path / "gentoo"
    rendered = _run_tideforge(
        "render",
        str(recipe_path),
        "--target",
        "gentoo",
        "--output",
        str(gentoo_out),
    )
    assert rendered.returncode == 0, rendered.stderr
    assert (gentoo_out / "profiles" / "repo_name").is_file()
    assert (gentoo_out / "metadata" / "layout.conf").is_file()
    ebuilds = list(gentoo_out.glob("*/*/*.ebuild"))
    assert len(ebuilds) == 1
    assert "EAPI=8" in ebuilds[0].read_text(encoding="utf-8")

    bad_recipe = dict(recipe, targets=["nonexistent-target"])
    bad_path = tmp_path / "bad.yaml"
    bad_path.write_text(yaml.safe_dump(bad_recipe, sort_keys=False), encoding="utf-8")
    failed = _run_tideforge("validate", str(bad_path))
    assert failed.returncode != 0
