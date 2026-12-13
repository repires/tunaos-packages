import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "report_desktop_parity",
    ROOT / "scripts" / "report-desktop-parity.py",
)
assert SPEC and SPEC.loader
gate = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = gate
SPEC.loader.exec_module(gate)

SCRIPT = ROOT / "scripts" / "report-desktop-parity.py"

GNOME_CORE = sorted(gate.DESKTOPS["gnome"].core_packages)
FULL_GNOME = GNOME_CORE + ["bash", "coreutils", "systemd"]


def run_gate(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def inventory(tmp_path: Path, name: str, lines: list[str]) -> str:
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def test_complete_gnome_edition_passes_all_checks() -> None:
    report = gate.evaluate(
        "gnome",
        FULL_GNOME,
        base=["bash", "coreutils"],
        sessions=["/usr/share/wayland-sessions/gnome.desktop"],
    )
    assert report["overall"] == "pass"
    assert report["checks"]["package_count"]["status"] == "pass"
    assert report["checks"]["session_file"]["status"] == "pass"
    assert report["checks"]["core_packages"]["missing"] == []


def test_skeleton_edition_fails_all_three_checks() -> None:
    report = gate.evaluate(
        "kde",
        ["bash", "coreutils"],
        base=["bash", "coreutils", "systemd", "kernel"],
        sessions=["/usr/share/wayland-sessions/niri.desktop"],
    )
    assert report["overall"] == "fail"
    assert report["checks"]["package_count"] == {
        "status": "fail",
        "edition_packages": 2,
        "base_packages": 4,
    }
    assert report["checks"]["session_file"]["status"] == "fail"
    assert report["checks"]["core_packages"]["missing"] == sorted(gate.DESKTOPS["kde"].core_packages)


def test_missing_inputs_mark_checks_not_run_and_overall_incomplete() -> None:
    report = gate.evaluate("niri", ["niri", "quickshell", "dms", "greetd"])
    assert report["checks"]["package_count"]["status"] == "not-run"
    assert report["checks"]["session_file"]["status"] == "not-run"
    assert report["checks"]["core_packages"]["status"] == "pass"
    assert report["overall"] == "incomplete"


def test_every_desktop_recognises_its_session_file() -> None:
    for desktop, spec in gate.DESKTOPS.items():
        session = sorted(spec.session_files)[0]
        lines = [f"/usr/share/wayland-sessions/{session}"]
        assert gate.found_session_files(lines, spec) == [session], desktop


def test_package_count_ignores_duplicate_lines_and_extra_columns() -> None:
    report = gate.evaluate(
        "gnome",
        FULL_GNOME + ["bash 5.2", ""],
        base=["bash"],
        sessions=["/usr/share/xsessions/gnome.desktop"],
    )
    assert report["checks"]["package_count"]["edition_packages"] == len(FULL_GNOME)
    assert report["overall"] == "pass"


def test_cli_report_only_exits_zero_on_failure(tmp_path: Path) -> None:
    packages = inventory(tmp_path, "packages.txt", ["bash"])
    sessions = inventory(tmp_path, "sessions.txt", [])
    result = run_gate("--desktop", "cosmic", "--packages", packages, "--sessions", sessions)
    assert result.returncode == 0
    assert '"overall": "fail"' in result.stdout
    assert '"cosmic-session"' in result.stdout


def test_cli_fail_on_error_exits_one_on_failure(tmp_path: Path) -> None:
    packages = inventory(tmp_path, "packages.txt", ["bash"])
    sessions = inventory(tmp_path, "sessions.txt", ["/usr/share/wayland-sessions/cosmic.desktop"])
    result = run_gate(
        "--desktop", "cosmic", "--packages", packages, "--sessions", sessions, "--fail-on-error"
    )
    assert result.returncode == 1
    assert "core_packages" in result.stderr


def test_cli_fail_on_error_exits_one_when_a_check_cannot_run(tmp_path: Path) -> None:
    packages = inventory(tmp_path, "packages.txt", FULL_GNOME)
    result = run_gate("--desktop", "gnome", "--packages", packages, "--fail-on-error")
    assert result.returncode == 1
    assert '"overall": "incomplete"' in result.stdout


def test_cli_missing_input_file_exits_two(tmp_path: Path) -> None:
    result = run_gate("--desktop", "gnome", "--packages", str(tmp_path / "absent.txt"))
    assert result.returncode == 2
