"""The ORAS lane builds against, and skips what is in, its own seed image.

hummingbird-x86_64 publishes to GHCR (owner direction 2026-12-02) and the
R2 prefix is frozen at 2026-11-14. If the build leg kept reading R2, every
leg would rebuild what the last one published (the served-NVR skip) and
could not BuildRequire it (the buildroot's [tunaos-hummingbird]), so legs
would never accumulate toward kde, niri and xfce. On the ORAS lane the leg
materialises the seed image and every reader uses it.
"""
from configparser import ConfigParser
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = yaml.safe_load((ROOT / '.github/workflows/publish-build-chain-rpms.yml').read_text())
CONFIGS = [ROOT / 'mock' / f'hummingbird-ci{suffix}.cfg' for suffix in ('', '-aarch64')]
R2 = 'baseurl=https://repo.tunaos.org/hummingbird/20251124-$basearch/'


def steps():
    return WORKFLOW['jobs']['build']['steps']


def step(name):
    return next(s for s in steps() if s.get('name') == name)


def test_the_oras_leg_materialises_its_seed_before_it_lists_what_is_served():
    names = [s.get('name') for s in steps()]
    seed = step("Materialise the cell's ORAS seed image")
    assert "inputs.distribution == 'oras'" in seed['if']
    assert 'materialize-consumed-repo.py' in seed['run']
    assert 'TUNAOS_REPO_DIR=' in seed['run'] and 'SERVED_INDEX=file://' in seed['run']
    assert names.index("Materialise the cell's ORAS seed image") < names.index(
        'List what the published index already serves') < names.index('Build the cell')


def test_served_nvrs_and_rebuild_names_read_the_seed_when_present():
    run = step('List what the published index already serves')['run']
    assert '${SERVED_INDEX:-https://repo.tunaos.org/${R2_PATH}/}' in run
    assert '--published-index "$SERVED_INDEX"' in run


def _load_repos(config, mounted, monkeypatch):
    config_opts = {
        'dnf.conf': '[fedora]\n[updates]\n',
        'plugin_conf': {'bind_mount_opts': {'dirs': []}},
    }
    seed_metadata = '/run/tunaos-repo/repository/repodata/repomd.xml'
    with monkeypatch.context() as context:
        context.setattr('os.path.isfile', lambda path: mounted and path == seed_metadata)
        exec(compile(config.read_text(), str(config), 'exec'),
             {'config_opts': config_opts, 'include': lambda _name: None})
    repos = ConfigParser(interpolation=None)
    repos.read_string(config_opts['dnf.conf'])
    return repos, config_opts['plugin_conf']['bind_mount_opts']['dirs']


@pytest.mark.parametrize('config', CONFIGS, ids=lambda path: path.name)
@pytest.mark.parametrize('mounted', [True, False])
def test_only_the_mounted_seed_is_exempt_from_tunaos_signature_checks(config, mounted, monkeypatch):
    repos, mounts = _load_repos(config, mounted, monkeypatch)
    repo = repos['tunaos-hummingbird']
    assert (('/run/tunaos-repo', '/run/tunaos-repo') in mounts) == mounted
    if mounted:
        assert repo['baseurl'] == 'file:///run/tunaos-repo/repository'
        assert repo['gpgcheck'] == repo['repo_gpgcheck'] == '0'
    else:
        assert f"baseurl={repo['baseurl']}" == R2
        assert repo['gpgcheck'] == repo['repo_gpgcheck'] == '1'
        assert repo['gpgkey'] == 'file:///etc/pki/mock/RPM-GPG-KEY-TunaOS'


def test_build_chain_mounts_the_seed():
    text = (ROOT / 'scripts/build-chain.sh').read_text()
    assert 'UTAH_MOUNT_ARGS+=(-v "${TUNAOS_REPO_DIR}:/run/tunaos-repo:Z")' in text
