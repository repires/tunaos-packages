"""A cell that could not read its upstream re-runs once, then stays red (#489)."""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run(tmp_path, first_log, second_ok=False, second_log=None):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in ("run-cell-with-upstream-retry.sh", "classify-chain-failures.py"):
        shutil.copy(ROOT / "scripts" / name, scripts / name)
    count = tmp_path / "count"
    (scripts / "run-package-factory-cell.sh").write_text(
        f"""#!/usr/bin/env bash
n=$(( $(cat {count} 2>/dev/null || echo 0) + 1 )); echo $n > {count}
if [ $n = 1 ]; then cat <<'LOG'
{first_log}
LOG
exit 1; fi
{'exit 0' if second_ok else 'cat <<' + chr(39) + 'LOG' + chr(39) + chr(10) + (second_log or first_log) + chr(10) + 'LOG' + chr(10) + 'exit 1'}
"""
    )
    summary = tmp_path / "summary"
    result = subprocess.run(
        ["bash", "scripts/run-cell-with-upstream-retry.sh"],
        cwd=tmp_path, capture_output=True, text=True,
        env={**os.environ, "CELL_ID": "c", "UPSTREAM_RETRY_DELAY": "0",
             "OUT_DIR": str(tmp_path / "out"), "GITHUB_STEP_SUMMARY": str(summary)},
    )
    runs = int(count.read_text())
    return result, runs, summary.read_text() if summary.exists() else ""


FETCH = "Curl error (23): Failed writing for https://mirror.fcix.net/x-primary.xml.zck"


def test_transient_fetch_failure_passes_on_the_single_rerun(tmp_path):
    result, runs, _ = run(tmp_path, FETCH, second_ok=True)
    assert result.returncode == 0 and runs == 2


def test_persistent_fetch_failure_stays_red_and_is_labelled_infra(tmp_path):
    result, runs, summary = run(tmp_path, FETCH)
    assert result.returncode == 1 and runs == 2
    assert "upstream unavailable (infra): `mirror.fcix.net`" in summary
    assert "TUNAOS_UPSTREAM_UNAVAILABLE cell=c host=mirror.fcix.net" in result.stdout


def test_a_build_failure_is_not_retried(tmp_path):
    result, runs, _ = run(tmp_path, "gcc: error: boom\nCurl error (6) earlier")
    assert result.returncode == 1 and runs == 1
    assert "TUNAOS_UPSTREAM_UNAVAILABLE" not in result.stdout


def test_upstream_retry_followed_by_build_failure_does_not_label_infra(tmp_path):
    result, runs, summary = run(tmp_path, FETCH, second_ok=False, second_log="gcc: error: boom")
    assert result.returncode == 1 and runs == 2
    assert "TUNAOS_UPSTREAM_UNAVAILABLE" not in result.stdout
    assert "failed again after one re-run" not in summary
