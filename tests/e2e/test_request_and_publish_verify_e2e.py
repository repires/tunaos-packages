"""End-to-end tests for request planning, track adoption, and wave HTTP verification."""

from __future__ import annotations

import functools
import gzip
import http.server
import json
import shutil
import socketserver
import subprocess
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import build_request  # noqa: E402


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return


def _serve_directory(directory: Path):
    handler = functools.partial(_QuietHandler, directory=str(directory))
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    return server, f"http://127.0.0.1:{port}"


def _write_rpm_repo(repo_dir: Path, *rpm_names: str) -> None:
    repodata = repo_dir / "repodata"
    repodata.mkdir(parents=True, exist_ok=True)
    (repodata / "repomd.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<repomd xmlns="http://linux.duke.edu/metadata/repo">\n'
        '  <data type="primary"><location href="repodata/primary.xml.gz"/></data>\n'
        "</repomd>\n",
        encoding="utf-8",
    )
    entries = "".join(
        f'<package><location href="Packages/{name}"/></package>' for name in rpm_names
    )
    (repodata / "primary.xml.gz").write_bytes(
        gzip.compress(f"<metadata>{entries}</metadata>".encode())
    )


def test_request_cli_json_and_isolated_adopt_e2e(tmp_path: Path) -> None:
    """Resolve a real desktop request via CLI JSON and adopt atomically in tmp_path."""
    out_json = tmp_path / "request.json"
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "request.py"),
            "gnome 51 on hummingbird",
            "--json",
            str(out_json),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "# gnome 51 on hummingbird" in result.stdout

    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["target"] == "hummingbird"
    assert payload["desktop"] == "gnome"
    assert payload["release"] == "51"
    assert "hummingbird-x86_64" in payload["cells"]
    assert payload["build_order"] == "build-order-hummingbird-desktops.yml"

    # Exercise track adoption on an isolated copy of declaration files.
    work = tmp_path / "repo"
    work.mkdir()
    for rel in (
        build_request.TRACK_DECLARATIONS
        + build_request.TRACK_DECISIONS
        + ("manifests/package-factory.yaml",)
    ):
        dest = work / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dest)

    move_plan = build_request.resolve(
        "gnome 52 on hummingbird",
        factory_path=work / "manifests" / "package-factory.yaml",
        builds_path=work / "manifests" / "package-builds.yaml",
    )
    assert move_plan.is_move
    moved_decls = tuple(
        build_request.Declaration(
            path=work / d.path.relative_to(ROOT),
            occurrences=d.occurrences,
        )
        for d in move_plan.declarations
    )
    patched = build_request.Plan(
        request=move_plan.request,
        target=move_plan.target,
        desktop=move_plan.desktop,
        release=move_plan.release,
        declared_release=move_plan.declared_release,
        architectures=move_plan.architectures,
        roots_manifest=move_plan.roots_manifest,
        build_order=move_plan.build_order,
        report_json=move_plan.report_json,
        drift_mode=move_plan.drift_mode,
        cells=move_plan.cells,
        served_index=move_plan.served_index,
        roots=move_plan.roots,
        source_paths=move_plan.source_paths,
        declarations=moved_decls,
        decisions=move_plan.decisions,
        notes=move_plan.notes,
        unmeasurable=move_plan.unmeasurable,
    )
    changed = build_request.adopt(patched, apply=True)
    changed_rel = {Path(p).relative_to(work).as_posix() for p in changed}
    assert changed_rel == set(build_request.TRACK_DECLARATIONS)
    for rel in build_request.TRACK_DECLARATIONS:
        assert "src/gnome-52" in (work / rel).read_text(encoding="utf-8")


def test_verify_published_wave_over_http_e2e(tmp_path: Path) -> None:
    """Verify staged RPM waves against a real local HTTP rpm-md repository."""
    staged = tmp_path / "staged"
    staged.mkdir()
    (staged / "hello-1.0-1.el10.x86_64.rpm").write_text("rpm", encoding="utf-8")
    (staged / "oversteer-0.8.3+git1234.el10.noarch.rpm").write_text("rpm", encoding="utf-8")
    (staged / "hello-1.0-1.el10.src.rpm").write_text("srpm", encoding="utf-8")

    served = tmp_path / "served"
    _write_rpm_repo(
        served,
        "hello-1.0-1.el10.x86_64.rpm",
        "oversteer-0.8.3.git1234.el10.noarch.rpm",
    )

    server, base_url = _serve_directory(served)
    try:
        ok = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "verify-published-wave.py"),
                "--served-url",
                base_url,
                "--staged",
                str(staged),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert ok.returncode == 0, ok.stderr
        assert "all 2 published package(s) are served" in ok.stdout

        # Drop one package from the served index and verify failure is caught.
        _write_rpm_repo(served, "hello-1.0-1.el10.x86_64.rpm")
        missing = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "verify-published-wave.py"),
                "--served-url",
                base_url,
                "--staged",
                str(staged),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert missing.returncode == 1
        assert "oversteer-0.8.3.git1234.el10.noarch.rpm" in missing.stderr
    finally:
        server.shutdown()
        server.server_close()

    srpm_only = tmp_path / "srpm_only"
    srpm_only.mkdir()
    (srpm_only / "hello-1.0-1.el10.src.rpm").write_text("srpm", encoding="utf-8")
    empty_rc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS / "verify-published-wave.py"),
            "--served-url",
            base_url,
            "--staged",
            str(srpm_only),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert empty_rc.returncode == 2
