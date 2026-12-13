#!/usr/bin/env python3
"""CLI facade for rendering the factory site (issue #716).

Thin wrapper that re-exports the public API from:
  - factory_status_view: status page rendering, shared helpers, styles
  - repository_browser_view: repo overview/index pages, package browser

The original monolithic render-factory-site.py was split into two view modules.
This file preserves the exact `site.*` attribute surface used by tests and
callers while delegating all logic to the extracted modules.
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys

_dir = str(pathlib.Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import factory_status_view as _factory
import repository_browser_view as _browser

# --- Constants / module-level attrs (tests access these on `site`) ----------

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATUS_JSON = ROOT / "docs" / "factory-status.json"
CONTRACT = ROOT / "manifests" / "package-factory.yaml"
CELLS = ROOT / "manifests" / "package-builds.yaml"
REPO_CONTENTS = ROOT / "docs" / "repo-contents.json"
ADD_REPO = _browser.ADD_REPO
INDEX_FILE = _factory.INDEX_FILE
STALE_AFTER_DAYS = _factory.STALE_AFTER_DAYS
TOKENS_LIGHT = _factory.TOKENS_LIGHT
TOKENS_DARK = _factory.TOKENS_DARK
STATE_ICONS = _factory.STATE_ICONS
FILTER_SCRIPT = _browser.FILTER_SCRIPT

# --- Helpers / utilities (tests call these on `site`) -----------------------

load = _factory.load
parse_iso = _factory.parse_iso
stamp = _factory.stamp
days_between = _factory.days_between
baseurl = _factory.baseurl
slug = _factory.slug
pill = _factory.pill
delta_text = _factory.delta_text
bar = _factory.bar
thousands = _factory.thousands
esc = _factory.esc
coverage_rows = _factory.coverage_rows
render_hero = _factory.render_hero
render_coverage = _factory.render_coverage
render_unmeasured = _factory.render_unmeasured
render_desktop = _factory.render_desktop
render_config = _factory.render_config
style = _factory.style

# --- Repository browser API -------------------------------------------------

repo_rows = _browser.repo_rows
multi_index_note = _browser.multi_index_note
repo_freshness = _browser.repo_freshness
render_missing_indexes = _browser.render_missing_indexes
render_repo_overview = _browser.render_repo_overview
render_repo_index = _browser.render_repo_index
shell = _browser.shell
write_browser = _browser.write_browser

# --- Status page render (factory view) --------------------------------------

render = _factory.render

# --- CLI entry point ---------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=pathlib.Path,
                        default=ROOT / "site")
    parser.add_argument("--status", type=pathlib.Path, default=STATUS_JSON)
    parser.add_argument("--contract", type=pathlib.Path, default=CONTRACT)
    parser.add_argument("--cells", type=pathlib.Path, default=CELLS)
    parser.add_argument("--repo-contents", type=pathlib.Path,
                        default=REPO_CONTENTS,
                        help="snapshot of the served indexes from "
                             "scripts/snapshot-repo-contents.py; the package "
                             "browser is omitted if it is absent")
    parser.add_argument("--now", default=None,
                        help="ISO 8601 instant to measure staleness against "
                             "(default: now, UTC)")
    args = parser.parse_args(argv)

    now = (parse_iso(args.now) if args.now
           else dt.datetime.now(dt.UTC))
    contents = (load(args.repo_contents)
                if args.repo_contents and args.repo_contents.is_file()
                else None)
    page = render(load(args.status), load(args.contract), load(args.cells),
                  now, contents)

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "index.html").write_text(page, encoding="utf-8")
    if contents is not None:
        written = write_browser(contents, load(args.contract), args.out, now)
        print(f"wrote {written} package-browser pages")
    (args.out / ".nojekyll").write_text("", encoding="utf-8")
    print(f"wrote {args.out / 'index.html'} ({len(page)} bytes)")
    return 0

if __name__ == "__main__":
    sys.exit(main())