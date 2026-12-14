#!/usr/bin/env python3
"""Render the published RPM sources for a factory cell's native package manager."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("adapter", choices=("dnf-build", "dnf-verify", "zypper-build", "zypper-verify"))
    parser.add_argument("published_index", help="space-separated URLs from published_index.py")
    args = parser.parse_args()
    urls = args.published_index.split()
    if not urls:
        return

    exceptions = json.loads(Path(__file__).with_name("repo-metadata-exceptions.json").read_text(encoding="utf-8"))
    zypper = args.adapter.startswith("zypper-")
    building = args.adapter.endswith("-build")
    priority = (200 if zypper else 999) if building else 50
    for index, url in enumerate(urls):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.netloc != "repo.tunaos.org"
                or parsed.query or parsed.fragment or not parsed.path.endswith("/")):
            parser.error(f"expected an HTTPS directory on repo.tunaos.org, got {url!r}")
        prefix = parsed.path.removeprefix("/").removesuffix("/")
        print(f"""[tunaos-published-{index}]
name=TunaOS published index {index}
baseurl={url}
enabled=1
gpgcheck=1
repo_gpgcheck={0 if prefix in exceptions else 1}
gpgkey=file:///keys/tunaos-public.asc
priority={priority}""")
        if zypper:
            print("type=rpm-md\npkg_gpgcheck=1")
        elif building:
            # Priority is not enough: an old published glib2 bootstrap build
            # obsoletes the system package even from a gap-filler repo (#454).
            print("excludepkgs=glib2 glib2-devel glib2-static")
        print()


if __name__ == "__main__":
    main()
