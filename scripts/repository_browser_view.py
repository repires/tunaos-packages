"""Repository browser view for the published site (issue #716).

Extracted verbatim from scripts/render-factory-site.py. Renders the
repo overview/index pages and the shared HTML shell. Shared primitives
(esc, pill, style, date helpers) come from factory_status_view.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import sys

_dir = str(pathlib.Path(__file__).resolve().parent)
if _dir not in sys.path:
    sys.path.insert(0, _dir)

import factory_status_view as _factory

esc = _factory.esc
slug = _factory.slug
thousands = _factory.thousands
pill = _factory.pill
baseurl = _factory.baseurl
stamp = _factory.stamp
parse_iso = _factory.parse_iso
days_between = _factory.days_between
STALE_AFTER_DAYS = _factory.STALE_AFTER_DAYS
INDEX_FILE = _factory.INDEX_FILE
style = _factory.style

# How the repo is added on each format, shown on that index's browse page.
# A browser that shows you what is served but not how to consume it stops one
# step short of the question people actually arrive with.
ADD_REPO = {
    "rpm": ("dnf config-manager addrepo "
            "--set=baseurl={url} --set=name=tunaos --set=gpgcheck=0"),
    "deb": ("echo 'deb [trusted=yes] {url} ./' | "
            "sudo tee /etc/apt/sources.list.d/tunaos.list"),
    "pkg.tar.zst": "# add to /etc/pacman.conf:\n[{name}]\nServer = {url}",
    "gpkg": ("# /etc/portage/binrepos.conf/tunaos.conf (lsign public.gpg in "
             "/etc/portage/gnupg):\n[tunaos]\nsync-uri = {url}\nverify-signature = true"),
}


# --- the package browser ---------------------------------------------------
#
# The status page answers "how much of the plan is built". This answers the
# different question someone has when they are deciding whether to point a
# machine at repo.tunaos.org: what is actually IN it. Both are views of a
# measurement -- these pages are rendered from docs/repo-contents.json, which
# scripts/snapshot-repo-contents.py reads from the served indexes themselves,
# at the same URLs a package manager would use.
#
# Rows are written into the HTML, never fetched or generated at view time. The
# filter box is an inline script that only HIDES rows; with scripting off the
# page is the full list, and a reader is never looking at a subset the page
# has not told them about.

FILTER_SCRIPT = (
    "<script>"
    "(function(){"
    "var box=document.getElementById('q'),"
    "rows=document.querySelectorAll('#pkgs tbody tr'),"
    "out=document.getElementById('shown');"
    "if(!box)return;"
    "box.hidden=false;"
    "box.addEventListener('input',function(){"
    "var q=box.value.trim().toLowerCase(),n=0;"
    "for(var i=0;i<rows.length;i++){"
    "var hit=!q||rows[i].getAttribute('data-k').indexOf(q)>-1;"
    "rows[i].hidden=!hit;if(hit)n++;}"
    "out.textContent=q?(n+' of '+rows.length+' shown'):"
    "(rows.length+' packages');});"
    "})();"
    "</script>"
)


def repo_rows(contents: dict) -> list[dict]:
    """Index rows in a stable order, biggest first, unreachable at the top.

    An index that could not be read is the most important row on the page, so
    it sorts above the ones that worked rather than below them.
    """
    rows = []
    for entry in contents.get("indexes", []):
        rows.append(dict(entry, slug=slug(entry["url"]),
                         count=len(entry.get("packages") or [])))
    rows.sort(key=lambda r: (r["error"] is None, r["count"]), reverse=True)
    return rows


def multi_index_note(rows: list[dict]) -> str:
    """Say why one target/arch can occupy two rows.

    el10 x86_64 does (#467): two publishers write to disjoint prefixes. With
    every other column identical, the two rows otherwise read as a bug."""
    seen, repeated = set(), set()
    for row in rows:
        for arch in row["arches"] or [""]:
            key = (row["target"], arch)
            (repeated if key in seen else seen).add(key)
    if not repeated:
        return ""
    which = ", ".join(f"{t} {a}".strip() for t, a in sorted(repeated))
    return (f'<p class="lede">{which} appears more than once, and that is '
            "correct: two publishers write to disjoint prefixes, so one "
            "target and arch can have several indexes (#467). They are "
            "different repositories, not duplicates &mdash; the "
            "<em>Index</em> column is what tells them apart.</p>")


def repo_freshness(contents: dict, now: dt.datetime) -> tuple[int, str]:
    """Age of the snapshot in days, and the sentence that states it."""
    generated = contents.get("generated")
    if not generated:
        return 0, "Snapshot time not recorded."
    age = days_between(now, parse_iso(generated))
    when = f"Read from the live indexes on {esc(stamp(generated))}"
    if age == 0:
        return age, f"{when} (today)."
    return age, f"{when} &mdash; {age} day{'' if age == 1 else 's'} ago."


def render_missing_indexes(contents: dict, contract: dict) -> str:
    """Declared targets this listing cannot show, and why.

    Absence is the one thing a browser must never render as nothing. On
    2026-08-26 opensuse-tumbleweed was serving a resolvable index on BOTH
    arches and did not appear here at all, because its published_index was
    still undeclared -- so the page showed five targets and implied that was
    all of them. A gap is a finding; it gets a row."""
    shown = {row["target"] for row in contents.get("indexes", [])}
    missing = [t for t in sorted(contract.get("targets") or {})
               if t not in shown]
    if not missing:
        return ""
    items = "".join(
        f"<li><strong>{esc(t)}</strong> <span class=\"dim\">"
        f"{esc((contract['targets'][t] or {}).get('format', 'rpm'))}</span>"
        "</li>" for t in missing)
    return (
        "<h2>Declared, but not listed here</h2>"
        f'<p class="lede">{len(missing)} target'
        f"{'' if len(missing) == 1 else 's'} the factory contract declares "
        "have no <code>published_index</code>, so this page cannot read them. "
        "That is NOT the same as having nothing published: a target can be "
        "serving packages while its index is still undeclared, and it would "
        "be invisible here until the contract names it. Check the target "
        "before concluding it is empty.</p>"
        f'<ul class="gaps">{items}</ul>')


def render_repo_overview(contents: dict, contract: dict,
                         now: dt.datetime) -> str:
    """packages.html: every served index, with a way into each."""
    rows = repo_rows(contents)
    totals = contents.get("totals", {})
    age, freshness = repo_freshness(contents, now)
    dead = [r for r in rows if r["error"]]

    alarm = ""
    if age > STALE_AFTER_DAYS:
        alarm = (f'<p class="alarm">{pill("critical", "stale")} This listing '
                 f"is {age} days old. The repository may have changed since; "
                 "ask the index itself before relying on this page.</p>")
    if dead:
        names = ", ".join(f"{esc(r['target'])} ({esc(r['url'])})"
                          for r in dead)
        alarm += (f'<p class="alarm">{pill("critical", "unreachable")} '
                  f"{len(dead)} declared index"
                  f"{'' if len(dead) == 1 else 'es'} could not be read: "
                  f"{names}. Packages served there are missing from this "
                  "listing, and may be missing from the repository.</p>")

    body = [
        "<h1>Package browser</h1>",
        '<p class="sub">What <code>repo.tunaos.org</code> is serving right '
        "now, read from the same indexes your package manager reads.</p>",
        '<p class="lede">Every index the factory contract declares as '
        "published, and every package in it. Source packages are left out: "
        "they are build inputs, and the served tree excludes them too.</p>",
        '<div class="tiles">',
        f'<div class="tile"><div class="tile-n">'
        f'{thousands(totals.get("names", 0))}</div><div class="tile-k">package names'
        f'</div><div class="tile-s">distinct, across every index</div></div>',
        f'<div class="tile"><div class="tile-n">'
        f'{thousands(totals.get("packages", 0))}</div><div class="tile-k">packages'
        f'</div><div class="tile-s">counting each index separately</div>'
        f'</div>',
        f'<div class="tile"><div class="tile-n">{len(rows)}</div>'
        f'<div class="tile-k">served indexes</div>'
        f'<div class="tile-s">{len(dead)} unreachable</div></div>',
        "</div>",
        f'<p class="measured">{freshness}</p>',
        alarm,
        "<h2>Indexes</h2>",
        multi_index_note(rows),
        "<table><thead><tr><th>Target</th><th>Arch</th><th>Format</th>"
        '<th class="num">Packages</th><th>Index</th></tr></thead><tbody>',
    ]
    for row in rows:
        arches = ", ".join(row["arches"]) or "any"
        if row["error"]:
            count = pill("critical", "unreachable")
            link = f'<code>{esc(row["url"])}</code>'
        else:
            count = (f'<a href="repo/{esc(row["slug"])}.html">'
                     f'{thousands(row["count"])}</a>')
            link = baseurl(row["url"], row["format"])
        body.append(
            f"<tr><td>{esc(row['target'])}</td><td>{esc(arches)}</td>"
            f"<td><code>{esc(row['format'])}</code></td>"
            f'<td class="num">{count}</td><td>{link}</td></tr>')
    body.append("</tbody></table>")
    for row in dead:
        body.append(f'<p class="reason"><strong>{esc(row["target"])}</strong> '
                    f'{esc(row["url"])}: <code>{esc(row["error"])}</code></p>')
    body.append(render_missing_indexes(contents, contract))
    return "".join(body)


def render_repo_index(row: dict, contents: dict, now: dt.datetime) -> str:
    """One index's full package list."""
    _, freshness = repo_freshness(contents, now)
    packages = row.get("packages") or []
    arches = ", ".join(row["arches"]) or "any"
    recipe = ADD_REPO.get(row["format"], "")
    how = ""
    if recipe:
        how = (f"<h2>Using it</h2><pre><code>"
               f"{esc(recipe.format(url=row['url'], name=row['target']))}"
               f"</code></pre>"
               '<p class="reason">These lines turn signature checking OFF '
               "(<code>gpgcheck=0</code> / <code>trusted=yes</code>), and "
               "that is a compromise, not a recommendation. The packages and "
               "the apt <code>InRelease</code> ARE signed &mdash; but the "
               "public key is not published at a URL this page can point you "
               "at, so there is currently no way to state a verifying recipe "
               "that works. Until there is, treat this repository as one you "
               "are choosing to trust on the strength of its transport.</p>")

    body = [
        f"<h1>{esc(row['target'])} <span class=\"arch\">{esc(arches)}</span>"
        "</h1>",
        f'<p class="sub">{baseurl(row["url"], row["format"])}</p>',
        f'<p class="measured">{freshness} '
        f'<a href="../packages.html">All indexes</a> &middot; '
        f'<a href="../index.html">Factory status</a></p>',
        how,
        "<h2>Packages</h2>",
        '<input id="q" type="search" hidden placeholder="Filter by package '
        'or source name" aria-label="Filter packages">',
        f'<p class="measured" id="shown">{thousands(len(packages))} packages</p>',
        '<table id="pkgs"><thead><tr><th>Package</th><th>Version</th>'
        "<th>Arch</th><th>Source</th></tr></thead><tbody>",
    ]
    for pkg in packages:
        # Strip the always-'0:' epoch: it is noise on every row and the two
        # packages that carry a real epoch still show theirs.
        evr = pkg["evr"][2:] if pkg["evr"].startswith("0:") else pkg["evr"]
        source = pkg.get("source") or ""
        key = esc(f"{pkg['name']} {source}".lower())
        name = esc(pkg["name"])
        if pkg.get("location"):
            href = row["url"].rstrip("/") + "/" + pkg["location"].lstrip("/")
            name = f'<a href="{esc(href)}">{name}</a>'
        body.append(
            f'<tr data-k="{key}"><td>{name}</td><td><code>{esc(evr)}</code>'
            f"</td><td>{esc(pkg['arch'])}</td>"
            f'<td class="dim">{esc(source)}</td></tr>')
    body.append("</tbody></table>")
    return "".join(body)


def shell(title: str, description: str, body: str, *, depth: int = 0,
          script: str = "") -> str:
    """The page frame both the status page and the browser pages wear."""
    up = "../" * depth
    return (
        "<!doctype html>"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{esc(title)}</title>"
        f'<meta name="description" content="{esc(description)}">'
        f"{style()}</head><body><div class=wrap>"
        f"{body}"
        "<footer>Generated by <code>scripts/render-factory-site.py</code> "
        "from <code>docs/repo-contents.json</code>, which "
        "<code>scripts/snapshot-repo-contents.py</code> reads from the served "
        "indexes themselves. Nothing here is a hand-kept list. "
        f'<a href="{up}index.html">Factory status</a> &middot; '
        '<a href="https://github.com/tuna-os/tunaos-packages">Source</a>.'
        f"</footer></div>{script}</body></html>"
    )


def write_browser(contents: dict, contract: dict, out: pathlib.Path,
                  now: dt.datetime) -> int:
    """packages.html plus one page per readable index."""
    rows = repo_rows(contents)
    (out / "packages.html").write_text(
        shell("TunaOS package browser",
              "Every package repo.tunaos.org is serving, read from the "
              "published indexes themselves.",
              render_repo_overview(contents, contract, now)),
        encoding="utf-8")
    pages = out / "repo"
    pages.mkdir(parents=True, exist_ok=True)
    written = 1
    for row in rows:
        if row["error"]:
            continue                       # named on the overview, no list
        (pages / f"{row['slug']}.html").write_text(
            shell(f"{row['target']} packages — TunaOS",
                  f"The {len(row['packages'])} packages served at "
                  f"{row['url']}.",
                  render_repo_index(row, contents, now),
                  depth=1, script=FILTER_SCRIPT),
            encoding="utf-8")
        written += 1
    return written
