"""The xfce-el10 clean-install verify must be able to resolve its own deps.

It could not, on EITHER arch (#482). The aarch64 cell surfaced it, but the
cause was arch-independent: gtkgreet Requires greetd and
xfce4-pulseaudio-plugin Required pulseaudio, and neither name existed in any
repository the build-chain verify enables.

Measured 2026-08-22 from published metadata, across all eight:

    EPEL 10 x86_64 (25729 pkgs) / aarch64 (25572)   greetd no  pulseaudio no
    CS10 AppStream x86_64 (4726) / aarch64 (4651)   greetd no  pulseaudio no
    CS10 BaseOS   x86_64 / aarch64                  greetd no  pulseaudio no
    CS10 CRB      x86_64 / aarch64                  greetd no  pulseaudio no

Two different problems wearing one error message:

  greetd     IS ours and IS published, live at rpm/el10/{arch}. The
             build-chain branch just never passed PUBLISHED_INDEX, unlike
             both tideforge branches, so it could not see anything this
             factory publishes.
  pulseaudio does not exist on EL10 at all. pipewire-pulseaudio OBSOLETES it
             and provides pulseaudio-daemon -- but not the bare name.
"""
from __future__ import annotations

import configparser
import glob
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIFY = ROOT / "scripts" / "verify-package-factory-cell.sh"
SPEC = Path(glob.glob(str(ROOT / "src/xfce-wayland/xfce4-pulseaudio-plugin/*.spec"))[0])


def test_the_build_chain_install_uses_both_el10_indexes(tmp_path):
    out = tmp_path / "cell"
    artifacts = out / "artifacts"
    artifacts.mkdir(parents=True)
    (artifacts / "fake.rpm").touch()
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    docker.chmod(0o755)
    subprocess.run(
        ["bash", str(VERIFY)], cwd=ROOT, check=True,
        env=dict(os.environ, ENGINE="build-chain", TARGET="el10", ARCHITECTURE="x86_64",
                 IMAGE="unused", OUT_DIR=str(out), PATH=f"{tmp_path}:{os.environ['PATH']}"),
    )
    repos = configparser.ConfigParser()
    repos.read(out / "tunaos-published.repo", encoding="utf-8")
    assert [(repos[name]["baseurl"], repos[name].getint("priority")) for name in repos.sections()] == [
        ("https://repo.tunaos.org/repo/10/x86_64/", 50),
        ("https://repo.tunaos.org/xfce/10-stream-x86_64/", 50),
    ]


def test_the_pulseaudio_plugin_requires_a_capability_that_exists_on_el10():
    """pipewire-pulseaudio provides pulseaudio-daemon and obsoletes
    pulseaudio, so the bare name can never resolve."""
    spec = SPEC.read_text(encoding="utf-8")
    assert "Requires: pulseaudio-daemon" in spec
    assert "\nRequires: pulseaudio\n" not in spec


def test_it_matches_what_upstream_fedora_requires():
    """Fedora's own xfce4-pulseaudio-plugin.spec requires pulseaudio-daemon
    and pavucontrol. Diverging would be a decision needing its own reason."""
    spec = SPEC.read_text(encoding="utf-8")
    assert "Requires: pavucontrol" in spec
