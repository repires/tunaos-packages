#!/usr/bin/env python3
"""Build order of wolfi/recipes/: a topological sort over the names each recipe makes.

A recipe depends on another when its environment.contents.packages or
dependencies.runtime names a package or subpackage that the other recipe makes.
Everything else comes from Wolfi. A cycle is an error, not a guess.

  order.py                      every recipe, dependencies first
  order.py --changed a.yaml ... the changed recipes, every recipe that needs them, and the
                                in-repo recipes all of those build on
  order.py --seeded --changed … the same without the recipes they build on: a seed repository
                                (main's last green build) already has those
  order.py --expected           apk file names every recipe at this commit makes
  order.py --apks-for NAME…     apk file names the named recipes make
  order.py --missing DIR        recipes whose expected apk files are missing from DIR
"""
import argparse
import pathlib
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent / 'recipes'


def subpackage_names(doc):
    """Return expanded subpackage names for a parsed melange recipe."""
    name = doc['package']['name']
    data = {d['name']: d.get('items') or {} for d in doc.get('data') or []}
    names = []
    for sub in doc.get('subpackages') or []:
        pattern = sub['name'].replace('${{package.name}}', name)
        range_name = sub.get('range')
        if range_name:
            for key in data.get(range_name, {}):
                names.append(pattern.replace('${{range.key}}', str(key)))
        else:
            names.append(pattern)
    return names


def read_recipes():
    """Yield (path, parsed_doc) for each recipe after validating package.name."""
    for path in sorted(ROOT.glob('*.yaml')):
        doc = yaml.safe_load(path.read_text())
        name = doc['package']['name']
        if name != path.stem:
            sys.exit(f'{path}: package.name {name!r} must match the file name')
        yield path, doc


def expected_by_recipe():
    """Return {recipe_path: [apk_filename, ...]} for main packages and subpackages."""
    by_recipe = {}
    for path, doc in read_recipes():
        pkg = doc['package']
        name = pkg['name']
        suffix = f"-{pkg['version']}-r{pkg.get('epoch', 0)}.apk"
        names = dict.fromkeys([name, *subpackage_names(doc)])
        by_recipe[path] = [f'{pkg_name}{suffix}' for pkg_name in names]
    return by_recipe


def expected():
    """Return sorted expected apk filenames across every recipe."""
    return sorted({apk for apks in expected_by_recipe().values() for apk in apks})


def load():
    recipes = {}
    for _, doc in read_recipes():
        name = doc['package']['name']
        makes = {name} | set(subpackage_names(doc))
        needs = set(doc.get('environment', {}).get('contents', {}).get('packages', []))
        needs |= set(doc['package'].get('dependencies', {}).get('runtime', []))
        recipes[name] = (makes, {n.split('=')[0].split('~')[0] for n in needs})
    maker = {m: r for r, (makes, _) in recipes.items() for m in makes}
    return {r: sorted({maker[n] for n in needs if n in maker} - {r})
            for r, (_, needs) in recipes.items()}


def topo(graph):
    order, state = [], {}

    def visit(n, path):
        if state.get(n) == 'done':
            return
        if state.get(n) == 'open':
            sys.exit('dependency cycle: ' + ' -> '.join(path + [n]))
        state[n] = 'open'
        for d in graph[n]:
            visit(d, path + [n])
        state[n] = 'done'
        order.append(n)

    for n in sorted(graph):
        visit(n, [])
    return order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--changed', nargs='*', help='recipe files or names that changed')
    ap.add_argument('--seeded', action='store_true',
                    help='with --changed: do not add the recipes they build on')
    ap.add_argument('--expected', action='store_true',
                    help='print the apk file names every recipe makes')
    ap.add_argument('--apks-for', nargs='*', metavar='NAME',
                    help='print the apk file names the named recipes make')
    ap.add_argument('--missing', type=pathlib.Path, metavar='DIR',
                    help='print recipes whose expected apk files are missing from DIR')
    a = ap.parse_args()
    if a.expected:
        lines = expected()
        if lines:
            print('\n'.join(lines))
        return
    if a.apks_for is not None:
        wanted = {pathlib.Path(n).stem for n in a.apks_for}
        lines = sorted({apk for path, apks in expected_by_recipe().items()
                        if path.stem in wanted for apk in apks})
        if lines:
            print('\n'.join(lines))
        return
    if a.missing is not None:
        have = {p.name for p in a.missing.glob('*.apk')}
        missing = [
            f'wolfi/recipes/{path.name}'
            for path, apks in expected_by_recipe().items()
            if any(apk not in have for apk in apks)
        ]
        if missing:
            print('\n'.join(missing))
        return
    graph = load()
    order = topo(graph)
    if a.changed is not None:
        want = {pathlib.Path(c).stem for c in a.changed} & set(graph)
        grew = True
        while grew:
            grew = False
            for r, deps in graph.items():
                if r not in want and want & set(deps):
                    want.add(r)
                    grew = True
        need = set(want)
        stack = [] if a.seeded else list(want)
        while stack:
            for dep in graph[stack.pop()]:
                if dep not in need:
                    need.add(dep)
                    stack.append(dep)
        order = [r for r in order if r in need]
    if order:
        print('\n'.join(order))


if __name__ == '__main__':
    main()
