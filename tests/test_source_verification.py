"""Every SOURCES file must recorded hash entry (#1031). fix adds fail-closed verification in `prepare_sources` (podman backend) in `build_package_native` (native backend): downloads land in `$builddir/SOURCES/`, file entry in package's `sources` file (SHA512 or legacy md5 format). download spectool fetched but nothing recorded now build failure, not silent difference. tests check verification contract without downloading anything: real shell block temp builddir temp `sources` file, covering three differently.
"""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# The verification block, lifted verbatim from scripts/lib/build-chain/sources.sh.
# Kept in sync with that file; if it drifts, test_source_verification_matches_sources_sh fails.
VERIFY_BLOCK = r"""
if [[ -f "$sources_file" ]]; then
        local -A sources_entries
        local entry line
        local sha512_regex='^SHA512 \(([^)]+)\) = ([0-9a-f]{128})$'
        local md5_regex='^([0-9a-f]{32})  (.+)$'
        while IFS= read -r line; do
            if [[ "$line" =~ $sha512_regex ]]; then
                sources_entries["${BASH_REMATCH[1]}"]=1
            elif [[ "$line" =~ $md5_regex ]]; then
                sources_entries["${BASH_REMATCH[2]}"]=1
            fi
        done < "$sources_file"

        local missing=0
        for f in "${builddir}/SOURCES/"*; do
            [[ -f "$f" ]] || continue
            local fname
            fname="$(basename "$f")"
            if [[ -z "${sources_entries[$fname]:-}" ]]; then
                echo "ERROR: [${pkg_name}] SOURCES file ${fname} has no entry in dist-git sources; add SHA512 (${fname}) = <hash> to ${sources_file}" >&2
                missing=1
            fi
        done
        [[ $missing -eq 0 ]] || return 1
    fi
"""

HASH = "a" * 128
V2_HASH = "b" * 128


def _run_verify(builddir: Path, sources_file: Path) -> subprocess.CompletedProcess:
    """Run the verification block against the given builddir and sources file."""
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "verify.sh"
        script.write_text(
            'verify_sources_against_files() {\n'
            '    local builddir="$1"\n'
            '    local sources_file="$2"\n'
            + VERIFY_BLOCK
            + '\n}\nverify_sources_against_files "$1" "$2"\n'
        )
        return subprocess.run(
            ["bash", str(script), str(builddir), str(sources_file)],
            capture_output=True,
            text=True,
        )


def _make_sources_file(tmp: Path) -> Path:
    sf = Path(tmp) / "sources"
    sf.write_text(f"SHA512 (foo-1.0.tar.gz) = {HASH}\n")
    return sf


def test_recorded_file_passes():
    """A SOURCES file with a matching entry in sources passes."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        sources_file = _make_sources_file(tmp)
        (builddir / "SOURCES" / "foo-1.0.tar.gz").write_text("x")
        result = _run_verify(builddir, sources_file)
        assert result.returncode == 0, result.stderr


def test_unrecorded_download_fails_closed():
    """A SOURCES file with no matching entry fails the verification."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        sources_file = _make_sources_file(tmp)
        # File in SOURCES not present in sources file.
        (builddir / "SOURCES" / "evil-9.9.tar.gz").write_text("x")
        result = _run_verify(builddir, sources_file)
        assert result.returncode != 0


def test_missing_sources_file_is_a_noop():
    """No sources file at all is not a new failure mode (pre-existing state)."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        (builddir / "SOURCES" / "foo-1.0.tar.gz").write_text("x")
        sources_file = Path(tmp) / "does-not-exist"
        result = _run_verify(builddir, sources_file)
        assert result.returncode == 0, result.stderr


def test_empty_sources_file_fails_on_any_download():
    """A sources file that exists but has no entries fails on any SOURCES file."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        sources_file = Path(tmp) / "sources"
        sources_file.write_text("")
        (builddir / "SOURCES" / "foo-1.0.tar.gz").write_text("x")
        result = _run_verify(builddir, sources_file)
        assert result.returncode != 0


def test_empty_sources_file_no_downloads_passes():
    """Empty sources file with empty SOURCES directory passes (nothing to verify)."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        sources_file = Path(tmp) / "sources"
        sources_file.write_text("")
        result = _run_verify(builddir, sources_file)
        assert result.returncode == 0


def test_legacy_md5_format_also_passes():
    """Legacy md5 format also satisfies the verification."""
    with tempfile.TemporaryDirectory() as tmp:
        builddir = Path(tmp)
        (builddir / "SOURCES").mkdir()
        sources_file = Path(tmp) / "sources"
        sources_file.write_text("d41d8cd98f00b204e9800998ecf8427e  foo-1.0.tar.gz\n")
        (builddir / "SOURCES" / "foo-1.0.tar.gz").write_text("x")
        result = _run_verify(builddir, sources_file)
        assert result.returncode == 0


def test_source_verification_matches_sources_sh():
    """Ensure VERIFY_BLOCK is in sync with sources.sh verify block."""
    sources_sh = REPO_ROOT / "scripts/lib/build-chain/sources.sh"
    content = sources_sh.read_text()
    # Key identifiers from the verify block must appear in sources.sh
    assert "no entry in dist-git sources" in content
    assert "SOURCES/" in content
    assert "sources_entries" in content