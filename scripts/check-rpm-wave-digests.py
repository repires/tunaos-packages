#!/usr/bin/env python3
"""Compare staged RPM payload/header digests against an existing repo tree.

Evaluated in tuna-os/tunaos-packages#942: `rpmsign --addsign` changes an RPM's
whole-file digest without changing its immutable header or payload. Comparing
`SHA256HEADER` and `PAYLOADSHA256` makes exact re-publication idempotent while
detecting changed bytes published under an existing NEVRA.

Runs in report-only mode by default (logs WARNING lines to stderr and exits 0).
Pass `--fail-on-conflict` to exit non-zero when conflicts are found.
"""
from __future__ import annotations

import argparse
import collections
import pathlib
import re
import subprocess
import sys
from typing import NamedTuple

HERE = pathlib.Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from module_loader import load_script  # noqa: E402

QUERY_FORMAT = (
    "%{NAME}\\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}\\t%{ARCH}"
    "\\t%{SHA256HEADER}\\t%{PAYLOADSHA256}\\n"
)
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_BATCH_SIZE = 200


class RpmRecord(NamedTuple):
    path: pathlib.Path
    ident: object
    header_digest: str | None
    payload_digest: str | None

    @property
    def digest_key(self) -> str:
        hdr = self.header_digest or "none"
        pay = self.payload_digest or "none"
        return f"header={hdr},payload={pay}"


def _norm_digest(raw: str) -> str | None:
    cleaned = raw.strip().lower()
    if not cleaned or cleaned == "(none)":
        return None
    if not _HEX64.fullmatch(cleaned):
        return None
    return cleaned


def _parse_rpm_line(
    line: str,
    path: pathlib.Path,
    target: str,
    pi: object,
) -> RpmRecord | None:
    parts = line.rstrip("\r\n").split("\t")
    if len(parts) != 5:
        return None
    name, evr, arch, raw_hdr, raw_pay = (part.strip() for part in parts)
    if not name or not evr or not arch:
        return None
    hdr = _norm_digest(raw_hdr)
    pay = _norm_digest(raw_pay)
    if hdr is None and pay is None:
        return None
    ident = pi.identity("rpm", target, {"name": name, "evr": evr, "arch": arch})
    return RpmRecord(path=path, ident=ident, header_digest=hdr, payload_digest=pay)


def _run_rpm_query(paths: list[pathlib.Path]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["rpm", "-qp", "--nosignature", "--qf", QUERY_FORMAT, *(str(p) for p in paths)],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return None


def query_rpms(paths: list[pathlib.Path], target: str, pi: object) -> list[RpmRecord]:
    """Query NEVRA and header/payload digests for RPM files, skipping unreadable ones."""
    records: list[RpmRecord] = []
    for offset in range(0, len(paths), _BATCH_SIZE):
        chunk = paths[offset:offset + _BATCH_SIZE]
        proc = _run_rpm_query(chunk)
        if proc is None:
            return []
        lines = proc.stdout.splitlines()
        if proc.returncode == 0 and len(lines) == len(chunk):
            for path, line in zip(chunk, lines):
                rec = _parse_rpm_line(line, path, target, pi)
                if rec is not None:
                    records.append(rec)
            continue
        # Batch failed or line count mismatched (e.g. mixed dummy/corrupt files or
        # single-file test stubs): query each path on its own.
        if len(chunk) == 1:
            continue
        for path in chunk:
            single = _run_rpm_query([path])
            if single is None:
                return []
            if single.returncode != 0:
                continue
            single_lines = single.stdout.splitlines()
            if len(single_lines) != 1:
                continue
            rec = _parse_rpm_line(single_lines[0], path, target, pi)
            if rec is not None:
                records.append(rec)
    return records


def _list_binary_rpms(root: pathlib.Path) -> list[pathlib.Path]:
    if not root.is_dir():
        return []
    return sorted(
        path for path in root.rglob("*.rpm")
        if path.is_file() and not path.name.endswith(".src.rpm")
    )


def _format_location(path: pathlib.Path, root: pathlib.Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def check_wave_digests(
    staged_dir: pathlib.Path,
    repo_dir: pathlib.Path,
    *,
    fail_on_conflict: bool = False,
) -> tuple[list[dict], int]:
    """Check staged RPMs against existing repo RPMs; return (conflicts, exit_code)."""
    pi = load_script("publication_identity")
    target = str(repo_dir.resolve())

    staged_files = _list_binary_rpms(staged_dir)
    repo_files = _list_binary_rpms(repo_dir)

    staged_records = query_rpms(staged_files, target, pi)
    if not staged_records:
        print("==> digest check: skipped (no readable RPM headers)")
        return [], 0

    repo_records = query_rpms(repo_files, target, pi)
    staged_idents = {rec.ident for rec in staged_records}
    relevant_existing = [rec for rec in repo_records if rec.ident in staged_idents]

    conflicts = pi.detect_digest_conflicts(
        [(rec.ident, rec.digest_key) for rec in relevant_existing]
        + [(rec.ident, rec.digest_key) for rec in staged_records]
    )

    if not conflicts:
        print(
            f"==> digest check: {len(staged_records)} staged RPM(s) checked against "
            f"{len(repo_records)} existing RPM(s); no changed payloads"
        )
        return [], 0

    existing_by_ident: dict[object, list[RpmRecord]] = collections.defaultdict(list)
    for rec in relevant_existing:
        existing_by_ident[rec.ident].append(rec)
    staged_by_ident: dict[object, list[RpmRecord]] = collections.defaultdict(list)
    for rec in staged_records:
        staged_by_ident[rec.ident].append(rec)

    level = "ERROR" if fail_on_conflict else "WARNING"
    for conflict in conflicts:
        ident_dict = conflict["identity"]
        ident = pi.PackageIdentity(**ident_dict)
        nevra = f"{ident.name}-{ident.evr}.{ident.arch}"
        old_desc = [
            f"existing {_format_location(rec.path, repo_dir)} ({rec.digest_key})"
            for rec in existing_by_ident.get(ident, [])
        ]
        seen_staged: set[str] = set()
        new_desc: list[str] = []
        for rec in staged_by_ident.get(ident, []):
            rel = _format_location(rec.path, staged_dir)
            entry = f"staged {rel} ({rec.digest_key})"
            if rec.digest_key not in seen_staged:
                seen_staged.add(rec.digest_key)
                new_desc.append(entry)
        details = " vs ".join(old_desc + new_desc)
        print(
            f"{level}: changed payload/header under existing NEVRA {nevra}: {details}",
            file=sys.stderr,
        )

    mode = "failing" if fail_on_conflict else "report-only"
    print(
        f"==> digest check: {len(conflicts)} changed payload/header conflict(s) "
        f"under existing NEVRA ({mode})"
    )
    return conflicts, (1 if fail_on_conflict else 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check staged RPM payload/header digests against existing repo RPMs."
    )
    parser.add_argument("--staged", required=True, type=pathlib.Path)
    parser.add_argument("--repo", required=True, type=pathlib.Path)
    parser.add_argument(
        "--fail-on-conflict",
        action="store_true",
        help="Exit non-zero if a staged RPM changes payload/header under an existing NEVRA.",
    )
    args = parser.parse_args(argv)
    _, rc = check_wave_digests(
        args.staged,
        args.repo,
        fail_on_conflict=args.fail_on_conflict,
    )
    return rc


if __name__ == "__main__":
    sys.exit(main())
