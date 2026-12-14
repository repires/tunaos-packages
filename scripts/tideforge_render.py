"""Tideforge render (extracted from tideforge.py)."""
from __future__ import annotations

from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from tideforge_common import (
    fail,
    load_targets
)
from tideforge_build import (
    target_recipe
)
from tideforge_rpm import (
    render_rpm
)
from tideforge_deb import (
    render_deb
)
from tideforge_arch import (
    render_pkgbuild
)
from tideforge_gentoo import (
    render_ebuild
)

__all__ = ['render']


def render(recipe: dict, target: str) -> dict[str, str]:
    recipe = target_recipe(recipe, target)
    target_data = load_targets()[target]
    if target_data["format"] == "rpm":
        return render_rpm(recipe, target)
    if target_data["format"] == "deb":
        return render_deb(recipe, target)
    if target_data["format"] == "pkg.tar.zst":
        return render_pkgbuild(recipe, target)
    if target_data["format"] == "gpkg":
        return render_ebuild(recipe, target)
    fail(f"{target}: renderer for {target_data['format']} is scaffold-only")
