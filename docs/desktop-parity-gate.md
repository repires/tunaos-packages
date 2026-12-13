# Desktop parity gate

`scripts/report-desktop-parity.py` checks one edition image against the
parity rule in `docs/desktop-parity-audit.md`. The script reports the result
and does not fail the build by default. A consumer that wants a hard gate
adds `--fail-on-error`.

## The three checks

Each check gives a pass or fail verdict from image evidence. The report
fails when any check fails. When an input is missing, the check has status
`not-run` and the report has overall status `incomplete`. `incomplete`
means the evidence does not support a parity claim.

| Check | Pass condition |
| --- | --- |
| Package count | The edition has at least as many installed packages as the base image |
| Session file | The edition ships a session file for its desktop |
| Core packages | The edition installs the core package set of its desktop |

The session check looks for the session files of the desktop in
`/usr/share/wayland-sessions/` and `/usr/share/xsessions/`. The core
package check uses the core set of the desktop. The GNOME core set comes
from `scripts/verify-gnome-desktop-experience.py`, so the report and the
verifier use the same set.

## Inputs

A packages file holds one installed package name per line. Extra columns
after the name are ignored. The package manager of the image produces the
list:

```bash
rpm -qa --qf '%{NAME}\n' > packages.txt
dpkg-query -W -f '${binary:Package}\n' > packages.txt
```

Names use catalog naming. A consumer maps distro-specific names to catalog
names before it runs the report.

A sessions file holds one session file path per line:

```bash
find /usr/share/wayland-sessions /usr/share/xsessions -name '*.desktop' 2>/dev/null > sessions.txt
```

One edition needs three lists: the edition packages, the base packages and
the session files.

## Run

```bash
python3 scripts/report-desktop-parity.py \
  --desktop gnome \
  --packages edition-packages.txt \
  --base-packages base-packages.txt \
  --sessions session-files.txt
```

The report is JSON on stdout. A skeleton edition, an edition without a
session file or an edition without the core packages fails the report:

```json
{
  "desktop": "gnome",
  "checks": {
    "core_packages": {"missing": ["gnome-shell"], "required": ["gnome-shell"], "status": "fail"},
    "package_count": {"base_packages": 900, "edition_packages": 120, "status": "fail"},
    "session_file": {"found": [], "session_files": ["gnome.desktop"], "status": "fail"}
  },
  "overall": "fail"
}
```

Exit code 0 means the report ran. Exit code 1 with `--fail-on-error` means
a check failed or could not run. Exit code 2 means an input file does not
exist.

## Desktops

| Desktop | Session files | Core packages |
| --- | --- | --- |
| cosmic | `cosmic.desktop` | cosmic-comp, cosmic-greeter, cosmic-session, xdg-desktop-portal-cosmic |
| gnome | `gnome.desktop`, `gnome-wayland.desktop` | See the GNOME verifier script |
| kde | `plasma.desktop`, `plasmax11.desktop` | kwin, plasma-desktop, plasma-workspace, xdg-desktop-portal-kde |
| niri | `niri.desktop` | dms, greetd, niri, quickshell |
| xfce | `xfce.desktop`, `xfce-wayland.desktop` | xfce4-panel, xfce4-session, xfdesktop, xfwl4 |

## Status

The default mode is report-only. The skeleton editions in this repository
fail the report today. The hard gate stays open: a consumer adds
`--fail-on-error` to its image build when the editions pass. See
`ROADMAP.md`.
