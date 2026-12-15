"""Verify that verify_recorded_sources fails closed on unrecorded spectool downloads."""
from __future__ import annotations

import subprocess
from pathlib import Path
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "lib" / "build-chain" / "sources.sh"


def test_verify_recorded_sources_fails_closed_on_unrecorded():
    """verify_recorded_sources returns 1 when spectool downloads unrecorded files."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        # Create SOURCES directory in builddir
        builddir = tmp / "builddir"
        builddir.mkdir(parents=True)
        (builddir / "SOURCES").mkdir()

        # Create two dummy source tarballs in builddir SOURCES
        (builddir / "SOURCES" / "recorded-1.0.tar.gz").write_text("")
        (builddir / "SOURCES" / "unrecorded-2.0.tar.gz").write_text("")

        # Create sources file with only the first recorded
        sources_file = tmp / "sources"
        sources_file.write_text(
            "SHA512 (recorded-1.0.tar.gz) = " + "a" * 128 + "\n"
        )

        # Now call verify_recorded_sources
        result = subprocess.run(
            [
                "bash",
                "-c",
                f"""
set -euo pipefail
. "{SCRIPT}"
verify_recorded_sources "{builddir}" "{tmp}"
echo "EXIT_CODE=$?"
""",
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode != 0, (
            "verify_recorded_sources should fail (exit != 0) when unrecorded files exist, "
            f"but exited {result.returncode}. stderr: {result.stderr.strip()}"
        )


def test_verify_recorded_sources_passes_when_all_recorded():
    """verify_recorded_sources returns 0 when all files are recorded."""
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        # Create SOURCES directory in builddir
        builddir = tmp / "builddir"
        builddir.mkdir(parents=True)
        (builddir / "SOURCES").mkdir()

        # Create one source tarball in builddir SOURCES
        (builddir / "SOURCES" / "all-good-1.0.tar.gz").write_text("")

        # Create sources file recording it
        sources_file = tmp / "sources"
        sources_file.write_text(
            "SHA512 (all-good-1.0.tar.gz) = " + "b" * 128 + "\n"
        )

        # Call verify_recorded_sources
        result = subprocess.run(
            [
                "bash",
                "-c",
                f"""
set -euo pipefail
. "{SCRIPT}"
verify_recorded_sources "{builddir}" "{tmp}"
echo "EXIT_CODE=$?"
""",
            ],
            capture_output=True,
            text=True,
        )

        assert result.returncode == 0, (
            "verify_recorded_sources should pass (exit == 0) when all files are recorded, "
            f"but exited {result.returncode}. stderr: {result.stderr.strip()}"
        )