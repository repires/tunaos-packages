"""Keep published TunaOS repositories authenticated without network access in CI."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOST = "repo.tunaos.org"
EXCEPTIONS = ROOT / "scripts/repo-metadata-exceptions.json"
SECTION = re.compile(r"\s*\[([^\]]+)\]\s*")
OPTION = re.compile(r"\s*([\w]+)\s*=\s*(.*?)\s*")
URL = re.compile(r"https?://[^\s'\";,]+")
URL_ASSIGNMENT = re.compile(r"\b(\w+)=[\"'](?:\$\{\w+:-)?(https?://[^\s'\"}]+)")
VARIABLE = re.compile(r"\$\{(\w+)\}|\$(\w+)")
APT_SOURCE = re.compile(
    r"(?<![\w.-])(deb(?:-src)?)\s+(?:\[([^\]\n]*)\]\s+)?['\"]?([^\s'\"\\]+)"
)
ADD_REPO = re.compile(r"\b(?:zypper|dnf)\b[^\n]*\baddrepo\b")
RPM_URL_FIELDS = ("baseurl", "mirrorlist", "metalink")
APT_TRUST_OVERRIDES = {"trusted", "allow-insecure", "allow-weak", "allow-downgrade-to-insecure"}


def tuna_path(value):
    parsed = urlsplit(value)
    if parsed.scheme in {"http", "https"} and parsed.hostname == HOST:
        return parsed.path.strip("/")
    return None


def rpm_findings(text, exceptions):
    # Mock embeds DNF stanzas in Python strings; installer heredocs can use a
    # variable for the base URL. Inspect those without executing either file.
    urls = dict(URL_ASSIGNMENT.findall(text))
    sections = []
    options = None
    field = ""
    for number, line in enumerate(text.splitlines(), 1):
        if section := SECTION.fullmatch(line):
            options = {}
            sections.append((number, section[1], options))
            field = ""
        elif options is not None and (setting := OPTION.fullmatch(line)):
            field, value = setting.groups()
            options[field] = value.split(" #", 1)[0].strip()
        elif options is not None and field in RPM_URL_FIELDS and line[:1].isspace():
            options[field] += " " + line.split("#", 1)[0].strip()
        else:
            field = ""

    for number, name, options in sections:
        location = " ".join(options.get(key, "") for key in RPM_URL_FIELDS)
        location = VARIABLE.sub(lambda m: urls.get(m[1] or m[2], m[0]), location)
        key = VARIABLE.sub(lambda m: urls.get(m[1] or m[2], m[0]), options.get("gpgkey", ""))
        for url in dict.fromkeys(URL.findall(location)):
            prefix = tuna_path(url)
            if prefix is None:
                continue
            label = f"{number} [{name}] {url}"
            if (options.get("gpgcheck") != "1" or options.get("pkg_gpgcheck", "1") != "1"
                    or not key.startswith(("file:/", "https://", "http://"))):
                yield f"{label}: requires gpgcheck=1 and a gpgkey"
            if options.get("repo_gpgcheck") != "1" and prefix not in exceptions:
                yield f"{label}: requires repo_gpgcheck=1 or a documented exact-prefix exception"


def script_findings(text):
    # A printf placeholder or shell variable can receive a published index
    # from the factory manifest. Require the same trust setup as a literal
    # TunaOS URL; only a literal file: source is unconditionally exempt.
    for number, line in enumerate(text.replace("\\\n", " ").splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for source in APT_SOURCE.finditer(line):
            kind, options, url = source.groups()
            dynamic_binary_index = kind == "deb" and url.startswith(("%s", "$", "{url}"))
            if tuna_path(url) is None and not dynamic_binary_index:
                continue
            settings = dict(word.lower().split("=", 1) for word in (options or "").split()
                            if "=" in word)
            if (not settings.get("signed-by")
                    or any(settings.get(key, "no") not in {"no", "false", "0"}
                           for key in APT_TRUST_OVERRIDES)):
                yield f"{number}: published APT source requires signed-by without trust overrides"
        if command := ADD_REPO.search(line):
            args = line[command.end():]
            urls = URL.findall(args)
            if any(tuna_path(url) is not None for url in urls) or re.search(r"\$|\{url\}|%s", args):
                # addrepo cannot pin a key consistently across zypper and DNF.
                # Use an explicit .repo stanza for a published source instead.
                yield f"{number}: use a signed .repo stanza for a published addrepo source"


def test_published_repo_definitions_require_signatures():
    exceptions = json.loads(EXCEPTIONS.read_text(encoding="utf-8"))
    assert all(prefix == prefix.strip("/") and prefix and reason.strip()
               for prefix, reason in exceptions.items())
    failures = []
    for directory in ("contrib", "mock"):
        for path in sorted((ROOT / directory).rglob("*")):
            if path.is_file() and path.suffix in {"", ".cfg", ".conf", ".repo", ".sh"}:
                findings = rpm_findings(path.read_text(encoding="utf-8"), exceptions)
                failures.extend(f"{path.relative_to(ROOT)}:{finding}" for finding in findings)
    for path in sorted((ROOT / "scripts").rglob("*")):
        if path.suffix in {".sh", ".py"} and path.is_file():
            findings = script_findings(path.read_text(encoding="utf-8"))
            failures.extend(f"{path.relative_to(ROOT)}:{finding}" for finding in findings)
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize(("url", "options", "expected"), [
    ("https://repo.tunaos.org/gnome49/", "gpgcheck=1\ngpgkey=file:///keys/tunaos.asc", False),
    ("https://repo.tunaos.org/gnome49/other/", "gpgcheck=1\ngpgkey=file:///keys/tunaos.asc", True),
    ("https://repo.tunaos.org/gnome49/", "gpgcheck=0\ngpgkey=file:///keys/tunaos.asc", True),
    ("https://repo.tunaos.org/gnome49/", "gpgcheck=1", True),
    ("file:///factory-repo", "gpgcheck=0", False),
    ("https://repo.tunaos.org.example/", "gpgcheck=0", False),
])
def test_rpm_exception_only_covers_metadata_for_the_named_prefix(url, options, expected):
    definition = f'BASE="${{BASE:-{url}}}"\n[tunaos]\nbaseurl=${{BASE}}\n{options}\n'
    assert bool(list(rpm_findings(definition, {"gnome49": "waiting on a signed index"}))) is expected


def test_rpm_gate_checks_urls_on_continuation_lines():
    definition = "[mixed]\nbaseurl=file:/local\n    https://repo.tunaos.org/other/\ngpgcheck=0\n"
    assert list(rpm_findings(definition, {}))


@pytest.mark.parametrize(("line", "expected"), [
    ('printf "deb [trusted=yes] %s ./\\n" "$published_url"', True),
    ('printf "deb [signed-by=/keys/tunaos.asc trusted=yes] %s ./\\n" "$published_url"', True),
    ("deb https://repo.tunaos.org/tideforge/ubuntu/ ./", True),
    ("deb [signed-by=/keys/tunaos.asc] https://repo.tunaos.org/tideforge/ubuntu/ ./", False),
    ("deb [trusted=yes] file:/factory-repo ./", False),
    ('cp "$root"/artifacts/*.deb "$out/artifacts/"', False),
    ('printf "deb-src %s %s %s\\n" "$upstream" "$suite" "$components"', False),
    ('zypper addrepo --no-gpgcheck \\\n  "$published_url" tunaos', True),
    ("zypper addrepo --no-gpgcheck file:///factory-repo local", False),
])
def test_script_gate_catches_literal_and_generated_sources(line, expected):
    assert bool(list(script_findings(line))) is expected
