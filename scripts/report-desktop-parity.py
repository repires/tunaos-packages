#!/usr/bin/env python3
"""Report desktop parity for one edition image, without failing the build.

The report answers three falsifiable questions about an edition image:

1. Package count: the edition has at least as many installed packages as
   the base image.
2. Session file: the edition ships a desktop session file for its desktop
   in ``/usr/share/wayland-sessions/`` or ``/usr/share/xsessions/``.
3. Core packages: the edition installs the core package set of its desktop.

Input is package-manager agnostic. A packages file holds one installed
package name per line, as produced by ``rpm -qa --qf '%{NAME}\\n'`` or
``dpkg-query -W -f '${binary:Package}\\n'``. A sessions file holds one
session file path per line, as produced by a ``find`` over the two session
directories. Names use catalog naming; a consumer maps distro names to
catalog names before it runs this report.

The default mode is report-only: the exit code stays 0 and the JSON report
carries the verdict. ``--fail-on-error`` promotes the report to a gate: the
exit code is 1 when any check fails or cannot run. See
``docs/desktop-parity-gate.md``.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


def _gnome_core_packages() -> frozenset[str]:
    # The GNOME verifier script owns the GNOME core set. Load it from the
    # sibling file so this report and that verifier cannot drift apart.
    sibling = Path(__file__).resolve().parent / "verify-gnome-desktop-experience.py"
    spec = importlib.util.spec_from_file_location("verify_gnome_desktop_experience", sibling)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load GNOME core packages from {sibling}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return frozenset(module.REQUIRED_GNOME_PACKAGES)


@dataclass(frozen=True)
class DesktopSpec:
    session_files: frozenset[str]
    core_packages: frozenset[str]


DESKTOPS: dict[str, DesktopSpec] = {
    "cosmic": DesktopSpec(
        session_files=frozenset({"cosmic.desktop"}),
        core_packages=frozenset(
            {"cosmic-comp", "cosmic-greeter", "cosmic-session", "xdg-desktop-portal-cosmic"},
        ),
    ),
    "gnome": DesktopSpec(
        session_files=frozenset({"gnome.desktop", "gnome-wayland.desktop"}),
        core_packages=_gnome_core_packages(),
    ),
    "kde": DesktopSpec(
        session_files=frozenset({"plasma.desktop", "plasmax11.desktop"}),
        core_packages=frozenset(
            {"kwin", "plasma-desktop", "plasma-workspace", "xdg-desktop-portal-kde"},
        ),
    ),
    "niri": DesktopSpec(
        session_files=frozenset({"niri.desktop"}),
        core_packages=frozenset({"dms", "greetd", "niri", "quickshell"}),
    ),
    "xfce": DesktopSpec(
        session_files=frozenset({"xfce.desktop", "xfce-wayland.desktop"}),
        core_packages=frozenset({"xfce4-panel", "xfce4-session", "xfdesktop", "xfwl4"}),
    ),
}


def parse_package_names(lines: Iterable[str]) -> list[str]:
    """Return sorted unique package names from inventory lines.

    Extra columns after the name are ignored, so ``rpm -qa`` output with a
    version column works unchanged.
    """
    names = {line.strip().split()[0] for line in lines if line.strip()}
    return sorted(names)


def found_session_files(lines: Iterable[str], spec: DesktopSpec) -> list[str]:
    """Return sorted session basenames from inventory lines that match the desktop."""
    found = set()
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        basename = stripped.rsplit("/", 1)[-1]
        if basename in spec.session_files:
            found.add(basename)
    return sorted(found)


def evaluate(
    desktop: str,
    installed: Iterable[str],
    base: Iterable[str] | None = None,
    sessions: Iterable[str] | None = None,
) -> dict:
    """Build the parity report for one desktop from inventory lines."""
    spec = DESKTOPS[desktop]
    installed_names = parse_package_names(installed)
    installed_set = set(installed_names)

    checks: dict[str, dict] = {}

    if base is None:
        checks["package_count"] = {"status": "not-run", "reason": "no base package list given"}
    else:
        base_names = parse_package_names(base)
        checks["package_count"] = {
            "status": "pass" if len(installed_names) >= len(base_names) else "fail",
            "edition_packages": len(installed_names),
            "base_packages": len(base_names),
        }

    if sessions is None:
        checks["session_file"] = {"status": "not-run", "reason": "no session file list given"}
    else:
        found = found_session_files(sessions, spec)
        checks["session_file"] = {
            "status": "pass" if found else "fail",
            "session_files": sorted(spec.session_files),
            "found": found,
        }

    missing = sorted(set(spec.core_packages) - installed_set)
    checks["core_packages"] = {
        "status": "pass" if not missing else "fail",
        "required": sorted(spec.core_packages),
        "missing": missing,
    }

    statuses = {check["status"] for check in checks.values()}
    if "fail" in statuses:
        overall = "fail"
    elif "not-run" in statuses:
        overall = "incomplete"
    else:
        overall = "pass"
    return {"desktop": desktop, "checks": checks, "overall": overall}


def _read_lines(path: str) -> list[str]:
    with open(path, encoding="utf-8") as handle:
        return handle.readlines()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--desktop", required=True, choices=sorted(DESKTOPS), help="desktop of the edition")
    parser.add_argument("--packages", required=True, help="file with one installed package name per line")
    parser.add_argument("--base-packages", help="file with the base image package list, one name per line")
    parser.add_argument("--sessions", help="file with one session file path per line")
    parser.add_argument(
        "--fail-on-error",
        action="store_true",
        help="exit 1 when any check fails or cannot run (default: report only, exit 0)",
    )
    args = parser.parse_args()

    try:
        installed = _read_lines(args.packages)
        base = _read_lines(args.base_packages) if args.base_packages else None
        sessions = _read_lines(args.sessions) if args.sessions else None
    except OSError as error:
        print(f"desktop parity report failed: {error}", file=sys.stderr)
        return 2

    report = evaluate(args.desktop, installed, base, sessions)
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.fail_on_error and report["overall"] != "pass":
        failed = [name for name, check in report["checks"].items() if check["status"] != "pass"]
        print(f"desktop parity gate failed: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
