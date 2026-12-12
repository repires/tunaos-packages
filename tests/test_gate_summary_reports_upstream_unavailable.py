"""The Package factory gate summary names upstream-unavailable cells separately (#489)."""
from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "gate-summary.py"
WORKFLOW = ROOT / ".github" / "workflows" / "package-factory.yml"
REPO = "tuna-os/tunaos-packages"
PREFIX = f"repos/{REPO}/actions/"


def _zipped(filename: str, document: dict) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(filename, json.dumps(document))
    return base64.b64encode(buf.getvalue()).decode()


def _make_fake_gh(tmp_path: Path, responses: dict) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(
        """#!/usr/bin/env python3
import base64, json, os, pathlib, sys
args = sys.argv[1:]
endpoint = args[args.index("-H") + 2]
with open(os.environ["API_LOG"], "a", encoding="utf-8") as log:
    log.write(endpoint + "\\n")
responses = json.loads(pathlib.Path(os.environ["API_RESPONSES"]).read_text(encoding="utf-8"))
if endpoint not in responses:
    sys.exit(7)
value = responses[endpoint]
if isinstance(value, dict) and value.get("_error"):
    sys.exit(8)
if isinstance(value, dict) and "_text" in value:
    sys.stdout.write(value["_text"])
elif isinstance(value, dict) and "_zip" in value:
    sys.stdout.buffer.write(base64.b64decode(value["_zip"]))
else:
    print(json.dumps(value))
""",
        encoding="utf-8",
    )
    gh.chmod(0o755)
    (tmp_path / "responses.json").write_text(json.dumps(responses), encoding="utf-8")
    return bin_dir


def _run_summary(
    tmp_path: Path,
    responses: dict,
    *,
    plan: str = "success",
    count: str = "2",
    counts: tuple[str, str, str] = ("2", "0", "0"),
    shards: tuple[str, str, str] = ("failure", "skipped", "skipped"),
    matrices: tuple[str, str, str] = ("", "", ""),
    batch_count: str = "1",
    batch_index: str = "0",
) -> tuple[subprocess.CompletedProcess, str, list[str]]:
    bin_dir = _make_fake_gh(tmp_path, responses)
    summary_file = tmp_path / "summary.md"
    api_log = tmp_path / "api.log"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": REPO,
        "GITHUB_RUN_ID": "100",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_STEP_SUMMARY": str(summary_file),
        "API_RESPONSES": str(tmp_path / "responses.json"),
        "API_LOG": str(api_log),
        "PLAN": plan,
        "COUNT": count,
        "COUNT_0": counts[0],
        "COUNT_1": counts[1],
        "COUNT_2": counts[2],
        "SHARD_0": shards[0],
        "SHARD_1": shards[1],
        "SHARD_2": shards[2],
        "MATRIX_0": matrices[0],
        "MATRIX_1": matrices[1],
        "MATRIX_2": matrices[2],
        "BATCH_COUNT": batch_count,
        "BATCH_INDEX": batch_index,
    }
    proc = subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
    )
    summary = summary_file.read_text(encoding="utf-8") if summary_file.exists() else ""
    calls = api_log.read_text(encoding="utf-8").splitlines() if api_log.exists() else []
    return proc, summary, calls


def _section(summary: str, heading: str) -> str:
    marker = f"### {heading}\n"
    start = summary.index(marker) + len(marker)
    rest = summary[start:]
    nxt = rest.find("\n### ")
    return rest if nxt < 0 else rest[:nxt]


def test_green_run_skips_api_and_reports_zero_failures(tmp_path: Path) -> None:
    m0 = json.dumps({"include": [{"id": "cell-a", "engine": "tideforge"}]})
    proc, summary, calls = _run_summary(
        tmp_path, {}, count="1", counts=("1", "0", "0"),
        shards=("success", "skipped", "skipped"), matrices=(m0, "", ""),
    )
    assert proc.returncode == 0
    assert calls == []
    assert "Result: **passed**" in summary
    assert "0 upstream unavailable (infra)" in summary


def test_zero_planned_cells_writes_short_passed_summary(tmp_path: Path) -> None:
    proc, summary, calls = _run_summary(
        tmp_path, {}, count="0", counts=("0", "0", "0"),
        shards=("skipped", "skipped", "skipped"), matrices=("", "", ""),
    )
    assert proc.returncode == 0
    assert calls == []
    assert "0 package action(s) planned" in summary


def test_gate_summary_separates_upstream_unavailable_from_build_failures(tmp_path: Path) -> None:
    tw = "tideforge-wayland-protocols-opensuse-tumbleweed-x86_64"
    bld = "tideforge-foo-el10-x86_64"
    ok_cell = "tideforge-bar-fedora-44-x86_64"
    m0 = json.dumps({
        "include": [
            {"id": tw, "engine": "tideforge"},
            {"id": bld, "engine": "tideforge"},
            {"id": ok_cell, "engine": "tideforge"},
        ]
    })
    responses = {
        PREFIX + "runs/100/attempts/1/jobs?per_page=100&page=1": {
            "jobs": [
                {"id": 1, "name": "plan", "conclusion": "success", "steps": []},
                {
                    "id": 11,
                    "name": f"build-0 / {tw}",
                    "conclusion": "failure",
                    "steps": [{"name": "Build on an exact miss", "conclusion": "failure"}],
                },
                {
                    "id": 12,
                    "name": f"build-0 / {bld}",
                    "conclusion": "failure",
                    "steps": [{"name": "Build on an exact miss", "conclusion": "failure"}],
                },
                {"id": 13, "name": f"build-0 / {ok_cell}", "conclusion": "success", "steps": []},
            ]
        },
        PREFIX + "jobs/11/logs": {
            "_text": (
                "2026-12-12T01:00:00Z ##[error]tideforge-wayland-protocols-opensuse-tumbleweed-x86_64: "
                "download.opensuse.org failed again after one re-run\n"
                f"2026-12-12T01:00:00Z TUNAOS_UPSTREAM_UNAVAILABLE cell={tw} host=download.opensuse.org\n"
            )
        },
        PREFIX + "jobs/12/logs": {
            "_text": (
                "2026-12-12T01:00:00Z upstream unavailable (infra): mirror.fcix.net failed; re-running\n"
                "2026-12-12T01:00:05Z main.c:10: error: expected ';'\n"
            )
        },
    }
    proc, summary, _ = _run_summary(
        tmp_path, responses, count="3", counts=("3", "0", "0"),
        shards=("failure", "skipped", "skipped"), matrices=(m0, "", ""),
    )
    assert proc.returncode == 0
    assert "Result: **failed**" in summary
    assert f"::error title=upstream unavailable (infra)::{tw}: download.opensuse.org" in proc.stdout

    upstream_sec = _section(summary, "Upstream unavailable (infra)")
    build_sec = _section(summary, "Build failures")
    assert tw in upstream_sec
    assert "upstream unavailable (infra): `download.opensuse.org`" in upstream_sec
    assert bld not in upstream_sec
    assert bld in build_sec
    assert tw not in build_sec


def test_non_build_step_upstream_fetch_is_classified_with_step_slice(tmp_path: Path) -> None:
    docker_cell = "tideforge-niri-debian-trixie-amd64"
    verify_skew = "tideforge-grim-opensuse-tumbleweed-x86_64"
    verify_smoke = "tideforge-waybar-opensuse-tumbleweed-x86_64"
    m0 = json.dumps({
        "include": [
            {"id": docker_cell, "engine": "tideforge"},
            {"id": verify_skew, "engine": "tideforge"},
            {"id": verify_smoke, "engine": "tideforge"},
        ]
    })
    responses = {
        PREFIX + "runs/100/attempts/1/jobs?per_page=100&page=1": {
            "jobs": [
                {
                    "id": 21,
                    "name": f"build-0 / {docker_cell}",
                    "conclusion": "failure",
                    "steps": [{"name": "Pull the declared build image", "conclusion": "failure"}],
                },
                {
                    "id": 22,
                    "name": f"build-0 / {verify_skew}",
                    "conclusion": "failure",
                    "steps": [
                        {"name": "Build on an exact miss", "conclusion": "success"},
                        {"name": "Validate package installation and smoke contract", "conclusion": "failure"},
                    ],
                },
                {
                    "id": 23,
                    "name": f"build-0 / {verify_smoke}",
                    "conclusion": "failure",
                    "steps": [
                        {"name": "Build on an exact miss", "conclusion": "success"},
                        {"name": "Validate package installation and smoke contract", "conclusion": "failure"},
                    ],
                },
            ]
        },
        PREFIX + "jobs/21/logs": {
            "_text": (
                "##[group]Run scripts/pull-container-image.sh\n"
                "Error response from daemon: toomanyrequests: You have reached your pull rate limit "
                "https://registry-1.docker.io/v2/\n"
            )
        },
        PREFIX + "jobs/22/logs": {
            "_text": (
                "##[group]Run bash scripts/verify-package-factory-cell.sh\n"
                "File './repodata/abc-appdata.tar.gz' not found on medium 'https://download.opensuse.org/tumbleweed/repo/oss/'\n"
            )
        },
        PREFIX + "jobs/23/logs": {
            "_text": (
                "##[group]Run bash scripts/run-cell-with-upstream-retry.sh\n"
                "File './repodata/old.tar.gz' not found on medium 'https://download.opensuse.org/tumbleweed/repo/oss/'\n"
                "re-running once in 300s\n"
                "##[group]Run bash scripts/verify-package-factory-cell.sh\n"
                "smoke assertion failed: missing binary\n"
            )
        },
    }
    proc, summary, _ = _run_summary(
        tmp_path, responses, count="3", counts=("3", "0", "0"),
        shards=("failure", "skipped", "skipped"), matrices=(m0, "", ""),
    )
    assert proc.returncode == 0
    upstream_sec = _section(summary, "Upstream unavailable (infra)")
    build_sec = _section(summary, "Build failures")
    assert docker_cell in upstream_sec and "registry-1.docker.io" in upstream_sec
    assert verify_skew in upstream_sec and "download.opensuse.org" in upstream_sec
    # Attempt-1 skew in the succeeded build step must not poison verify_smoke.
    assert verify_smoke in build_sec and verify_smoke not in upstream_sec


def test_superseded_upstream_failure_reports_passed_without_error_annotation(tmp_path: Path) -> None:
    m0 = json.dumps({"include": [{"id": "gnome50-el10-x86_64", "engine": "build-chain"}]})
    m1 = json.dumps({"include": [{"id": "gnome50-el10-x86_64-c1", "base_id": "gnome50-el10-x86_64", "engine": "build-chain"}]})
    responses = {
        PREFIX + "runs/100/attempts/1/jobs?per_page=100&page=1": {
            "jobs": [
                {
                    "id": 31,
                    "name": "build-0 / gnome50-el10-x86_64",
                    "conclusion": "failure",
                    "steps": [{"name": "Build on an exact miss", "conclusion": "failure"}],
                },
                {"id": 32, "name": "build-1 / gnome50-el10-x86_64-c1", "conclusion": "success", "steps": []},
            ]
        },
        PREFIX + "jobs/31/logs": {
            "_text": "TUNAOS_UPSTREAM_UNAVAILABLE cell=gnome50-el10-x86_64 host=mirror.fcix.net\n"
        },
    }
    proc, summary, _ = _run_summary(
        tmp_path, responses, count="2", counts=("1", "1", "0"),
        shards=("failure", "success", "skipped"), matrices=(m0, m1, ""),
    )
    assert proc.returncode == 0
    assert "Result: **passed**" in summary
    assert "::error" not in proc.stdout
    sup_sec = _section(summary, "Superseded by continuation")
    assert "gnome50-el10-x86_64" in sup_sec
    assert "mirror.fcix.net" in sup_sec


def test_child_batch_upstream_failure_is_aggregated(tmp_path: Path) -> None:
    m0 = json.dumps({"include": [{"id": "cell-a", "engine": "tideforge"}]})
    dispatch = {"batches": [{"batchIndex": 1, "runId": 200, "cells": ["cell-b"]}]}
    child_plan = {"shards": [[{"id": "cell-b", "engine": "tideforge"}], [], []]}
    responses = {
        PREFIX + "runs/100/artifacts?per_page=100&page=1": {
            "artifacts": [{
                "id": 101,
                "name": "factory-batch-dispatch-attempt1",
                "expired": False,
                "size_in_bytes": 200,
            }]
        },
        PREFIX + "artifacts/101/zip": {"_zip": _zipped("factory-batch-dispatch.json", dispatch)},
        PREFIX + "runs/200": {"id": 200, "run_attempt": 1, "status": "completed", "conclusion": "failure"},
        PREFIX + "runs/200/artifacts?per_page=100&page=1": {
            "artifacts": [{
                "id": 201,
                "name": "factory-plan-1-attempt1",
                "expired": False,
                "size_in_bytes": 200,
            }]
        },
        PREFIX + "artifacts/201/zip": {"_zip": _zipped("factory-plan.json", child_plan)},
        PREFIX + "runs/200/attempts/1/jobs?per_page=100&page=1": {
            "jobs": [{
                "id": 211,
                "name": "build-0 / cell-b",
                "conclusion": "failure",
                "steps": [{"name": "Build on an exact miss", "conclusion": "failure"}],
            }]
        },
        PREFIX + "jobs/211/logs": {
            "_text": "TUNAOS_UPSTREAM_UNAVAILABLE cell=cell-b host=download.opensuse.org\n"
        },
    }
    proc, summary, _ = _run_summary(
        tmp_path, responses, count="2", counts=("1", "0", "0"),
        shards=("success", "skipped", "skipped"), matrices=(m0, "", ""),
        batch_count="2", batch_index="0",
    )
    assert proc.returncode == 0
    assert "Result: **failed**" in summary
    upstream_sec = _section(summary, "Upstream unavailable (infra)")
    assert "cell-b" in upstream_sec
    assert "download.opensuse.org" in upstream_sec


def test_api_failure_warns_without_failing_summary_step(tmp_path: Path) -> None:
    m0 = json.dumps({"include": [{"id": "cell-a", "engine": "tideforge"}]})
    responses = {PREFIX + "runs/100/attempts/1/jobs?per_page=100&page=1": {"_error": True}}
    proc, summary, _ = _run_summary(
        tmp_path, responses, count="1", counts=("1", "0", "0"),
        shards=("failure", "skipped", "skipped"), matrices=(m0, "", ""),
    )
    assert proc.returncode == 0
    assert "::warning::" in proc.stdout
    assert "Result: **failed**" in summary


def test_workflow_wires_gate_summary_with_always() -> None:
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    gate = doc["jobs"]["gate"]
    assert gate["name"] == "Package factory gate"
    assert gate["permissions"]["actions"] == "read"
    step = next(s for s in gate["steps"] if "gate-summary.py" in str(s.get("run", "")))
    assert "always()" in str(step["if"])
    for key in ("GH_TOKEN", "PLAN", "COUNT", "SHARD_0", "MATRIX_0", "BATCH_COUNT"):
        assert key in step["env"]
