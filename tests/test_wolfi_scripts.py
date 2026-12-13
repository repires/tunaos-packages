"""Tests for wolfi/scripts/order.py and the apk format of scripts/oras_distribution.py."""
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parent.parent
ROOT = REPO / 'wolfi'
sys.path.insert(0, str(REPO / 'scripts'))
import oras_distribution as d  # noqa: E402


def order(*args):
    out = subprocess.run([sys.executable, str(ROOT / 'scripts/order.py'), *args],
                         check=True, capture_output=True, text=True).stdout
    return out.split()


def test_every_recipe_once_and_dependencies_first():
    names = order()
    assert sorted(names) == sorted(p.stem for p in (ROOT / 'recipes').glob('*.yaml'))
    # bootc builds against ostree-dev, which recipes/ostree.yaml makes.
    assert names.index('ostree') < names.index('bootc')


def test_changed_pulls_in_dependents():
    # Other recipes (flatpak, the desktops) need ostree too, so check only what bootc needs.
    names = order('--changed', 'recipes/ostree.yaml')
    assert names.index('ostree') < names.index('bootc')
    names = order('--changed', 'recipes/dracut.yaml')
    assert 'dracut' in names and 'bootc' not in names
    # bootc alone still builds ostree, which it builds against.
    assert order('--changed', 'recipes/bootc.yaml') == ['ostree', 'bootc']


def test_recipe_name_matches_file():
    import yaml
    for p in (ROOT / 'recipes').glob('*.yaml'):
        assert yaml.safe_load(p.read_text())['package']['name'] == p.stem


def test_kde_sources_come_from_the_cdn():
    # download.kde.org redirects to a random mirror; mirrors.mit.edu timed out for qca and
    # pulseaudio-qt (tunaos-packages#1211, run 48183228465). cdn.download.kde.org serves the
    # same files (same sha256) itself.
    bad = [p.name for p in (ROOT / 'recipes').glob('*.yaml') if '//download.kde.org/' in p.read_text()]
    assert not bad, f'use https://cdn.download.kde.org/ in: {bad}'


def test_configure_opts_have_no_unquoted_semicolon():
    # The opts go to a shell: an unquoted -DLIST=a;b;c ends the command at the first ';'
    # (qca ran "softstore", exit 127, tunaos-packages#1211, run 48180735590).
    import re

    import yaml
    bad = []
    for p in (ROOT / 'recipes').glob('*.yaml'):
        for step in yaml.safe_load(p.read_text()).get('pipeline') or []:
            opts = str((step.get('with') or {}).get('opts') or '')
            if re.search(r'''=[^\s"']*;''', opts):
                bad.append(p.name)
    assert not bad, f'quote the semicolon list in: {bad}'


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / 'repo'
    (r / 'x86_64').mkdir(parents=True)
    (r / 'x86_64' / 'APKINDEX.tar.gz').write_bytes(b'index')
    (r / 'x86_64' / 'bootc-1.0-r0.apk').write_bytes(b'apk')
    (r / 'tunaos-wolfi.rsa.pub').write_bytes(b'key')
    return r


def test_apk_repository_roundtrip(repo, tmp_path):
    selected = d.scope('apk', 'wolfi', 'x86_64')
    identity = d.prepare(repo, tmp_path / 'layout', selected)
    assert d.prepare(repo, tmp_path / 'again', selected) == identity
    d.extract(tmp_path / 'layout', identity, tmp_path / 'out', selected)
    for p in repo.rglob('*'):
        if p.is_file():
            assert (tmp_path / 'out' / p.relative_to(repo)).read_bytes() == p.read_bytes()
    index = json.loads((tmp_path / 'layout' / 'index.json').read_text())
    assert d.read_blob(tmp_path / 'layout', index['manifests'][0], d.MANIFEST)


def test_seeded_changed_leaves_out_what_it_builds_on():
    # With a seed repository, bootc alone builds; ostree comes from the seed.
    assert order('--seeded', '--changed', 'recipes/bootc.yaml') == ['bootc']
    # Dependents still rebuild: a changed ostree rebuilds bootc.
    names = order('--seeded', '--changed', 'recipes/ostree.yaml')
    assert names.index('ostree') < names.index('bootc')


def test_wolfi_recipes_plan_uses_seed_sha_on_push(tmp_path):
    workflow = yaml.safe_load((REPO / '.github/workflows/wolfi-recipes.yml').read_text())
    steps = {s.get('id'): s for s in workflow['jobs']['build']['steps'] if 'id' in s}
    assert 'seed_sha=' in steps['seed']['run']
    assert steps['plan']['env']['SEED_SHA'] == '${{ steps.seed.outputs.seed_sha }}'
    plan_script = steps['plan']['run']

    repo = tmp_path / 'repo'
    (repo / 'wolfi/scripts').mkdir(parents=True)
    (repo / 'wolfi/recipes').mkdir(parents=True)
    (repo / 'wolfi/packages/x86_64').mkdir(parents=True)
    shutil.copy2(ROOT / 'scripts/order.py', repo / 'wolfi/scripts/order.py')

    def git(*args):
        return subprocess.run(
            ['git', '-C', str(repo), *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    git('init', '-b', 'main')
    git('config', 'user.name', 'Test')
    git('config', 'user.email', 'test@example.com')

    for name in ('appstream', 'dracut'):
        (repo / f'wolfi/recipes/{name}.yaml').write_text(
            f'package:\n  name: {name}\n  version: "1.0"\n  epoch: 0\n'
        )
        (repo / f'wolfi/packages/x86_64/{name}-1.0-r0.apk').write_bytes(b'apk')
    git('add', 'wolfi/scripts/order.py', 'wolfi/recipes')
    git('commit', '-m', 'seed commit')
    c_seed = git('rev-parse', 'HEAD')

    # Side branch commit not an ancestor of main HEAD.
    git('checkout', '--orphan', 'side')
    (repo / 'side.txt').write_text('side\n')
    git('add', 'side.txt')
    git('commit', '-m', 'side commit')
    c_side = git('rev-parse', 'HEAD')

    # Cancelled push changes appstream at the same version/epoch.
    git('checkout', 'main')
    (repo / 'wolfi/recipes/appstream.yaml').write_text(
        '# updated\npackage:\n  name: appstream\n  version: "1.0"\n  epoch: 0\n'
    )
    git('add', 'wolfi/recipes/appstream.yaml')
    git('commit', '-m', 'cancelled push')
    c_cancelled = git('rev-parse', 'HEAD')

    # Next push changes dracut only.
    (repo / 'wolfi/recipes/dracut.yaml').write_text(
        '# updated\npackage:\n  name: dracut\n  version: "1.0"\n  epoch: 0\n'
    )
    git('add', 'wolfi/recipes/dracut.yaml')
    git('commit', '-m', 'next push')
    c_next = git('rev-parse', 'HEAD')

    fake_py = tmp_path / 'fake_py'
    (fake_py / 'pip').mkdir(parents=True)
    (fake_py / 'pip/__main__.py').write_text('')

    def run_plan(event, seeded, seed_sha, pr_base='', push_base=''):
        out = tmp_path / 'github_output'
        out.write_text('')
        env = os.environ.copy()
        env['PYTHONPATH'] = f"{fake_py}:{env['PYTHONPATH']}" if env.get('PYTHONPATH') else str(fake_py)
        env.update({
            'GITHUB_OUTPUT': str(out),
            'EVENT': event,
            'SEEDED': seeded,
            'SEED_SHA': seed_sha,
            'PR_BASE': pr_base,
            'PUSH_BASE': push_base,
        })
        subprocess.run(['bash', '-c', plan_script], cwd=repo, env=env, check=True)
        for line in out.read_text().splitlines():
            if line.startswith('mode='):
                return line.split('=', 1)[1].strip()
        raise AssertionError('mode not written to GITHUB_OUTPUT')

    # Push compares against SEED_SHA, so appstream from the cancelled run is rebuilt too.
    mode = run_plan('push', '1', c_seed, push_base=c_cancelled)
    assert mode.startswith('--changed ')
    assert set(mode.split()[1:]) == {
        'wolfi/recipes/appstream.yaml',
        'wolfi/recipes/dracut.yaml',
    }

    # Push with nothing new since the seed builds nothing.
    assert run_plan('push', '1', c_next, push_base=c_cancelled) == 'none'

    # Pull requests keep PR_BASE even when SEED_SHA is set.
    assert run_plan('pull_request', '1', c_seed, pr_base=c_cancelled) == '--changed wolfi/recipes/dracut.yaml'

    # Non-ancestor SEED_SHA falls back to PUSH_BASE.
    assert run_plan('push', '1', c_side, push_base=c_cancelled) == '--changed wolfi/recipes/dracut.yaml'
