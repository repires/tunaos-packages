"""The Niri Debian queue and recipe describe the Debian Sid closure.

The queue used to carry `suite: trixie` although the `debian` target builds in
debian:sid and publishes to tideforge/debian-sid.  That drift is invisible to
the generic queue validator: trixie is a valid suite, so nothing flagged the
wrong buildroot until the Sid index stayed empty (#1271).  Pin the two facts
this change adds: the suite follows the target contract, and the X11 companion
is part of the Sid stack with a real smoke check.
"""
from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _load(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_niri_debian_queue_uses_the_debian_target_suite() -> None:
    factory = _load(ROOT / "manifests" / "package-factory.yaml")
    queues = _load(ROOT / "manifests" / "target-queues" / "niri.yaml")
    debian_target = factory["targets"]["debian"]
    debian_queue = queues["queues"]["debian"]

    assert debian_target["suites"] == [debian_queue["suite"]]
    assert debian_queue["suite"] == "sid"
    assert "xwayland-satellite" in debian_queue["roots"]
    assert "niri-session-smoke" in debian_queue["gates"]


def test_xwayland_satellite_is_a_sid_recipe_with_session_smoke() -> None:
    recipe = _load(ROOT / "packages" / "xwayland-satellite" / "package.yaml")
    tree = _load(ROOT / "manifests" / "dependency-trees" / "niri.yaml")

    assert recipe["name"] == "xwayland-satellite"
    assert recipe["targets"] == ["debian"]
    assert recipe["source"]["sha256"] == (
        "8b32873d7d740143ce9efa3cfb43c17d0176b89d2e8ffaa497db709f154fc478"
    )
    assert recipe["dependencies"]["runtime"]["targets"]["debian"] == ["xwayland"]
    assert "xwayland-satellite" in recipe["verify"]["smoke"]
    assert "xwayland-satellite" in tree["nodes"]
