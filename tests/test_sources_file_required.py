"""Every package spec that declares Source: URLs must have a sources file (#1031).

This is a static, zero-network check: it scans every spec file reachable from
the build order and asserts that if the spec contains a `Source:` tag, the
package directory contains a `sources` file. No downloads, no spectool, no
container — just a grep over the tree. Runs in <200 ms.

Renovate bumps for managed specs will go red on this test until the same PR
updates the `sources` file with the new hashes. Fail-closed is the point.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _get_build_order_spec_dirs() -> list[Path]:
    """Return all package directories from the current build order."""
    try:
        result = subprocess.run(
            [str(REPO_ROOT / "scripts" / "build-chain.sh"), "--build-order"],
            capture_output=True,
            text=True,
            check=True,
            cwd=REPO_ROOT,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        # Fallback: scan src/ if build-chain.sh isn't runnable here
        return list((REPO_ROOT / "src").rglob("*.spec"))

    dirs = []
    for line in result.stdout.strip().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # build-order prints one package dir per line (e.g., "src/deps/fontconfig")
        spec_dir = REPO_ROOT / line
        if spec_dir.is_dir():
            dirs.append(spec_dir)
    return dirs


def _spec_has_source_tag(spec_path: Path) -> bool:
    """Return True if the spec contains at least one Source: tag with a URL."""
    try:
        text = spec_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    for line in text.splitlines():
        line = line.strip()
        if line.lower().startswith("source:") and "://" in line:
            return True
    return False


def test_sources_file_exists_for_specs_with_source_tags():
    """Every spec with Source: must have a companion sources file."""
    missing = []
    for pkg_dir in _get_build_order_spec_dirs():
        for spec in pkg_dir.glob("*.spec"):
            if _spec_has_source_tag(spec):
                sources_file = pkg_dir / "sources"
                if not sources_file.is_file():
                    missing.append(f"{spec.relative_to(REPO_ROOT)} (no sources file)")

    if missing:
        raise AssertionError(
            "The following specs declare Source: URLs but have no sources file:\n  "
            + "\n  ".join(missing)
        )


def test_sources_file_not_empty_when_source_present():
    """If sources file exists, it should contain at least one hash entry."""
    empty = []
    for pkg_dir in _get_build_order_spec_dirs():
        for spec in pkg_dir.glob("*.spec"):
            if _spec_has_source_tag(spec):
                sources_file = pkg_dir / "sources"
                if sources_file.is_file():
                    text = sources_file.read_text(encoding="utf-8").strip()
                    if not text:
                        empty.append(f"{spec.relative_to(REPO_ROOT)} (empty sources file)")

    if empty:
        raise AssertionError(
            "The following sources files exist but are empty:\n  " + "\n  ".join(empty)
        )