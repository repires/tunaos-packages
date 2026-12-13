"""A chain resume takes packages only from this repository's own runs.

`restore-partial-chain-output.py` finds a previous attempt's RPMs through the
artifacts API, which lists by name across the WHOLE repository. That is what
lets a later run reuse an earlier one's work, and it is also wider than it
looks: a pull request from a fork runs in this repository too, with a
read-only token that can still upload an artifact under any name, from
workflow files the pull request supplies.

The action key does not separate the two. It is stored inside the zip, so the
uploader writes it, and it is derived from committed inputs, so anyone can
compute the value a cell expects. A matching key says which inputs the RPMs
claim to come from, never who built them.

Nothing downstream asks either. build-chain.sh skips a package whose NVR is
already in the local repo, and publish-build-chain-rpms.yml signs whatever the
cell banked. So the restore is the last place where "who built this" can be
asked, and the listing already answers it for every artifact
(`workflow_run.repository_id` / `head_repository_id`).
"""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import zipfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "restore-partial-chain-output.py"

THIS_REPOSITORY = 1179466048
A_FORK = 900000001
OWN_RUN = {"repository_id": THIS_REPOSITORY, "head_repository_id": THIS_REPOSITORY}
FORK_RUN = {"repository_id": THIS_REPOSITORY, "head_repository_id": A_FORK}


def load_module():
    spec = importlib.util.spec_from_file_location("restore_partial", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _zip(path: pathlib.Path, key: str, *rpms: str) -> bytes:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("action-key.txt", key + "\n")
        for rpm in rpms:
            archive.writestr(f"artifacts/{rpm}", "rpm")
    return path.read_bytes()


def _run_main(module, monkeypatch, out: pathlib.Path) -> int:
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "tuna-os/tunaos-packages")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(sys, "argv", [
        "restore", "--cell-id", "gnome51-el10-x86_64",
        "--action-key", "matching-key", "--out-dir", str(out)])
    return module.main()


@pytest.mark.parametrize("workflow_run, trusted", [
    (OWN_RUN, True),
    (FORK_RUN, False),
    # A deleted fork: the API reports no head repository at all.
    ({"repository_id": THIS_REPOSITORY, "head_repository_id": None}, False),
    ({"head_repository_id": THIS_REPOSITORY}, False),
    ({}, False),
    (None, False),
])
def test_only_a_run_headed_by_this_repository_is_trusted(workflow_run, trusted):
    module = load_module()
    artifact = {"expired": False}
    if workflow_run is not None:
        artifact["workflow_run"] = workflow_run
    assert module.produced_by_this_repository(artifact) is trusted


def test_an_artifact_that_does_not_say_where_it_came_from_is_refused():
    """Refused, not assumed local: absence of evidence is the unsafe default."""
    module = load_module()
    module.api_get = lambda url, token: {"artifacts": [
        {"expired": False, "created_at": "2026-11-01T00:00:00Z",
         "archive_download_url": "https://example.invalid/unknown"},
    ]}
    assert module.unexpired_partials("tuna-os/tunaos-packages", "x-partial", "t") == []


def test_a_forks_matching_key_restores_nothing(tmp_path, monkeypatch):
    """The whole point: a correct key is not provenance.

    The fork's artifact has the name a resume queries, the key this cell
    expects and a well-formed package. Before this check all three were enough
    for the package to be skipped by the build and signed by the publisher.
    """
    module = load_module()
    blob = _zip(tmp_path / "fork.zip", "matching-key", "glib2-2.89.4-2.el10.x86_64.rpm")
    downloads = []
    module.api_get = lambda url, token: {"artifacts": [{
        "expired": False, "workflow_run": FORK_RUN,
        "created_at": "2026-11-13T00:00:00Z", "size_in_bytes": len(blob),
        "archive_download_url": "https://example.invalid/fork",
    }]}
    module.download_artifact = lambda url, token: downloads.append(url) or blob

    out = tmp_path / "cell"
    assert _run_main(module, monkeypatch, out) == 0, (
        "an untrusted candidate means build from scratch, never a failed cell")
    assert not out.exists(), "a fork's packages reached the local repo"
    assert downloads == [], "an untrusted artifact must not even be downloaded"


def test_a_newer_fork_artifact_does_not_shadow_this_repositorys_own(tmp_path, monkeypatch):
    """Dropping the fork's upload must not cost the resume it sat in front of."""
    module = load_module()
    blobs = {
        "https://example.invalid/fork": _zip(
            tmp_path / "fork.zip", "matching-key", "glib2-2.89.4-2.el10.x86_64.rpm"),
        "https://example.invalid/own": _zip(
            tmp_path / "own.zip", "matching-key", "pango-1.57.0-1.el10.x86_64.rpm"),
    }
    module.api_get = lambda url, token: {"artifacts": [
        {"expired": False, "workflow_run": FORK_RUN,
         "created_at": "2026-11-13T12:00:00Z", "size_in_bytes": 1,
         "archive_download_url": "https://example.invalid/fork"},
        {"expired": False, "workflow_run": OWN_RUN,
         "created_at": "2026-11-13T06:00:00Z", "size_in_bytes": 1,
         "archive_download_url": "https://example.invalid/own"},
    ]} if "name=gnome51-el10-x86_64-partial" in url else {"artifacts": []}
    module.download_artifact = lambda url, token: blobs[url]

    out = tmp_path / "cell"
    assert _run_main(module, monkeypatch, out) == 0
    assert sorted(p.name for p in (out / "artifacts").iterdir()) == [
        "pango-1.57.0-1.el10.x86_64.rpm"]
