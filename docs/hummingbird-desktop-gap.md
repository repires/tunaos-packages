# What Hummingbird's repository actually ships, and what it does not

> **2026-09-02 addendum.** Result 1 below ("Hummingbird is Fedora Rawhide") is half right. The half it got wrong set the build root for a month. Hummingbird *rebuilds* at Rawhide versions, yet its ABI (`glibc`, `openssl`, `python`, `perl`) is Fedora 44's. Its build root is Fedora 44 plus its Pulp repo. Three packages we published carry Rawhide's `GLIBC_2.44` and fail install on the target.

> [HUMMINGBIRD-TARGET.md](HUMMINGBIRD-TARGET.md) lists the measured table, the fixed root, and what the published prefix resolves. The gap counts below stay the same (re-measured 2026-09-02: gnome has 301 sources against Rawhide, 311 against Fedora 44).

Measured 2026-08-06. Every number below came from a real `rpm-md` index, not a name, a release number, or a base-image string. Reproduce with:

```
scripts/measure-hummingbird-gap.py \
  --report-json docs/hummingbird-desktop-gap.json \
  --build-order build-order-hummingbird-desktops.yml
```

`docs/hummingbird-desktop-gap.json` holds the machine-readable output: per-desktop package lists, `BuildRequires` cycles, and index checksums.

## Why this was measured

`LUKS hummingbird:gnome` fails on `tuna-os/tunaOS` (run 31100096864, job 92611346523). The build tags an image `gnome` with no GNOME inside, and the desktop contract blocks it. There is no `gnome-shell`, no wayland session file, no `gdm`, no `nautilus`, and no `gvfsd`. There is also no `xdg-desktop-portal-gnome`, no `gnome-keyring-daemon`, no `pipewire`/`wireplumber` user units, and no compiled `dconf` database.

The chain in that log is:

1. `Chroot not found in the given Copr project (hummingbird-20251124-x86_64)`
2. `TUNAOS_COPR_ENABLE_FAILED repo=jreilly1821/c10s-gnome-50-fresh`
3. `dnf versionlock` → `No package found` for `gnome-shell`, `mutter`, `gdm`, `gnome-session-wayland-session`, `gnome-settings-daemon`, `gnome-control-center`, `gsettings-desktop-schemas`, `gtk4`, `libadwaita`, `pango`, `xdg-desktop-portal`, and `xdg-desktop-portal-gnome`.

Step 3 is the key: the fallback to base repos found nothing. This document explains why.

## Index provenance

| index | revision | primary.xml sha256 | entries |
|---|---|---|---|
| `public-hummingbird/x86_64` | 1786016019 | `b92541eaf43fd4a8976710fa0035ae0c69b38aae7a0f241d61d87cd9bdd2a512` | 3384 binary package names, 16506 (name, evr, arch) tuples |
| Fedora Rawhide `Everything/x86_64/os` | 1785994410 | `dc3c7ec50508105e880c74f0178bf4723e770c73766654d833d1b2ad541e3774` | 66629 binary packages |
| Fedora Rawhide `Everything/source/tree` | 1785994313 | `87746b33eb94ca586ebc3d9407fc5c57ca6e8d9db8c899bc43aaa4fcd8ab5318` | 23178 SRPMs (used for BuildRequires ordering) |

The declared and observed checksums matched on all three.

## Finding 1 — Hummingbird is Fedora Rawhide, not EL10 and not Fedora 43

`build_scripts/lib.sh` on tunaOS sets `IS_FEDORA` when the base image ref contains `fedora`. `quay.io/hummingbird-community/bootc-os:latest` does not, so hummingbird runs the **el10** path of `manifests/desktops/gnome.yaml` — the COPR path for CentOS Stream 10 GNOME 50. That is a wrong match, and the index proves it:

| package | hummingbird | Fedora 43 | Fedora Rawhide (45) |
|---|---|---|---|
| glib2 | 2.89.3-1.hum1 | 2.86.5-1 | 2.89.3-1.fc45 |
| systemd | 261.2-1.hum1 | 258.10-1 | 261.2-1.fc45 |
| gcc | 16.1.1-2.hum1 | 15.3.1-1 | 16.1.1-4.fc45.1 |
| harfbuzz | 14.3.0-1.hum1 | — | 14.3.0-1.fc45 |
| qt6-qtbase | 6.11.1-5.hum1 | — | 6.11.1-5.fc45 |
| rust | 1.97.1-2.hum1 | — | 1.97.1-2.fc45 |
| meson | 1.11.2-2.hum1 | — | 1.11.2-2.fc45 |
| rpm | 6.0.1-6.hum1 | — | 6.0.92-2.fc45 |

Of 38 core packages in both indexes, **30 have the exact same upstream version *and* release as Rawhide** and differ only in dist tag. Every one of Hummingbird's 16506 index entries carries `.hum1`.

So Hummingbird is a Fedora Rawhide rebuild. It is not EL10 and it is nowhere near Fedora 43.

## Finding 2 — flipping `IS_FEDORA` would not have fixed it

The task brief was right to doubt that fix. If we send `hummingbird` to the `fedora` section of `manifests/desktops/gnome.yaml`, `dnf install gnome-shell …` hits Hummingbird's own repo, which has:

```
gnome-shell   no      gtk4       no      cairo    no      pipewire   no
mutter        no      libadwaita no      wayland  no      wireplumber no
gdm           no      pango      no      mesa     no      dconf      no
nautilus      no      gvfs       no      libdrm   no      polkit     no
gsettings-desktop-schemas no      xdg-desktop-portal no   at-spi2-core no
```

Of the 58 packages that tunaOS's GNOME manifest installs on a Fedora host, Hummingbird ships **one**: `avahi`. Name scans over all 3384 packages return zero hits for `cairo` (only `harfbuzz-cairo`), `wayland`, `mesa`, `libdrm`, `libxkbcommon`, `pixman`, `graphene`, `gdk`, `atk`, `at-spi`, `librsvg`, `json-glib`, `libsoup`, `accountsservice`, `NetworkManager`, `flatpak`, `gstreamer`, `upower`, `colord`, `iso-codes`, and `xkeyboard-config`.

The SBOM on the `amd64` image (`sha256:7fd344ca54b30cbc9566bd5ebaa133da2ebe5bea8d2ff656eecbfa6206243c3d.sbom`, SPDX-2.3, blob `sha256:bbe06272fa16dfc1…`) agrees. It lists 829 SPDX entries and 444 distinct names, with none of `gnome-shell`, `mutter`, `gdm`, `nautilus`, `gtk`, `cairo`, `wayland`, `mesa`, `pipewire`, or `pango`.

Hummingbird publishes a base OS. It does not publish a desktop.

## Finding 3 — Fedora Rawhide's binaries cannot simply be enabled instead

The easy shortcut — point `dnf` at Fedora Rawhide because Hummingbird tracks it — fails. The eight packages that *do* differ are core ABI dependencies:

| package | hummingbird | Rawhide | consequence |
|---|---|---|---|
| glibc | 2.43-8.hum1 | 2.44-1.fc45 | 637 Rawhide binaries require `GLIBC_2.44`, which Hummingbird does not provide |
| libxml2 | 2.15.3 (`libxml2.so.16`) | 2.13.9 (`libxml2.so.2`) | soname mismatch **in both directions** |
| openssl | 3.5.6 (`libcrypto.so.3`) | 4.0.1 (`libcrypto.so.4`) | soname mismatch |
| python3 | 3.14.6 | 3.15.0~b4 | different `libpython3.x.so.1.0` |
| fontconfig | 2.17.1 | 2.18.2 | (the same class of break that bit skipjack; see AGENTS.md) |

In the GNOME closure alone, 20 packages need `libxml2.so.2`, 5 need `GLIBC_2.44`, and 5 need `libcrypto.so.4` or `libssl.so.4`. Those are hard install failures, not warnings. We must **rebuild those packages against Hummingbird's buildroot**, which is what this repo exists to do.

## Finding 4 — the size of the gap

Roots are each desktop's `install_packages` plus `required_packages` from `manifests/hummingbird-desktops.yaml`. Closure follows transitive `Requires:` against Rawhide. It stops wherever Hummingbird can supply the capability from a package, `Provides:`, or shipped file.

| desktop | roots | already in target | binaries to build | **source packages to build** | tiers |
|---|---|---|---|---|---|
| gnome | 58 | 1 (`avahi`) | 405 | **298** | 10 |
| kde | 13 | 0 | 459 | **384** | 19 |
| cosmic | 22 | 0 | 201 | **163** | 10 |
| niri | 26 | 0 | 369 | **310** | 10 |
| xfce | 15 | 0 | 316 | **248** | 12 |
| **union** | | | | **670** | |

Two roots do not exist in Fedora, so dist-git cannot build them: `dms-greeter` (niri, DankMaterialShell) and `xfwl4` (xfce, the Wayland xfwm fork). Those stay `upstream_rpm:` or `local:` sources in the catalog.

This is not "a subset of GNOME is missing". It is the whole desktop stack (`mesa`, `webkitgtk`, `samba`, `gstreamer1`, `pipewire`, `pulseaudio`, `cairo`, `gtk3`, `gtk4`, `NetworkManager`) plus GNOME on top.

## Finding 5 — build order, and the bootstrap cycle

Tiers follow a topological order over the **BuildRequires** graph from Fedora's *source* repo index (which `rpm` records on `src` packages), condensed by strongly connected components first. If you order by runtime `Requires:` instead, you get one 142-package tier, which is wrong. `--source-reference ''` falls back to that mode, and the report marks the mode in `tier_ordering`.

Every desktop has a real `BuildRequires` cycle that no tier order can break. For GNOME it has 60 members:

```
ModemManager NetworkManager at-spi2-core bluez cairo colord flite gcr
gdk-pixbuf2 geoclue2 geocode-glib glib-networking glycin gnome-desktop3
gnome-settings-daemon gobject-introspection graphene gsettings-desktop-schemas
gssdp gstreamer1 gstreamer1-plugins-bad-free gstreamer1-plugins-base gtk3 gtk4
gupnp gupnp-igd gweather-locations json-glib libadwaita libcanberra
libcloudproviders libdecor libepoxy libgudev libgusb libgweather libical
libinput libmbim libnice libnotify libpcap libproxy libqmi libqrtr-glib
librsvg2 libsecret libsndfile libsoup3 libwacom mpg123 mutter pango pipewire
polkit ppp pulseaudio pygobject3 sbc upower xorg-x11-server-Xwayland
```

plus `{libglvnd, libva, mesa}` and `{libxkbcommon, xkeyboard-config}`. The generated build order sets `bootstrap: true` on these. They need the same two-pass method we use for EL10 (`src/gnome-50/glib2/glib2-bootstrap.spec` and `gobject-introspection-bootstrap.spec`), or a `--nocheck` reduced pass first. The mock config keeps Rawhide as a priority-99 fallback so the first pass has headers. Rawhide is never a repo on any built image.

## Finding 6 — the gap is a runtime closure, and Python pays for it

Re-measured 2026-08-08, after tier `niri-00` broke on eight `python-*` packages in runs 31231968581, 31242725235, and 31248093019. Hummingbird's index moved to revision `1786137625` (primary sha256 `3c2eaf99d82289b58747895801df4d7a9e5fbe4328899d7e93626b5ffb0f0c68`, 16617 `(name, evr, arch)` tuples), yet the Python column stayed at 3.14:

| | hummingbird | Fedora Rawhide (45) | Fedora 44 |
|---|---|---|---|
| python3 | 3.14.6-2.2.hum1 | 3.15.0~rc1-1.fc45 | 3.14.6-1.fc44 |

Rawhide finished the Python 3.15 rebuild; Hummingbird did not. Every `noarch` Python module has `Requires: python(abi) = <x.y>`, so this is not soft skew. **8919 of Rawhide's 66644 binary packages transitively need `python(abi) = 3.15`** and cannot enter this buildroot.

Hummingbird ships a *partial* Python stack: `pyproject-rpm-macros`, `python-srpm-macros 3.14`, `python3-devel`, `python3-setuptools 83.0.0`, `python3-pip 26.2`, `python3-packaging`, `python3-pytest`, `python3-pathspec`, `python3-pluggy` — and zero PEP 517 build backends. There is no `flit-core`, `hatchling`, `poetry-core`, `wheel`, `installer`, `build`, `editables`, `trove-classifiers`, `Cython`, or `expandvars`. So `%pyproject_buildrequires` emits a capability whose only provider is a Rawhide 3.15 build, and `dnf5` prints:

```
python3-flit-core-3.12.0-12.fc45.noarch requires python(abi) = 3.15,
  but none of the providers can be installed
installed package python3-pip-26.2-0.1.hum1.noarch requires python(abi) = 3.14
```

**Why the build order never listed them.** `measure-hummingbird-gap.py` runs `closure()` over runtime `Requires:` only. It uses `BuildRequires` to *order* that set, never to grow it. `tier_sources().link()` drops any requirement whose provider is not in the runtime build set:

```python
dependency = binary_to_source.get(provider)
...
if dependency and dependency in sources and dependency != source:
    edges[source].add(dependency)
```

A build backend never appears in a runtime closure, so it never entered the list. From the same Rawhide *source* index, **60 build-only providers with `python(abi)` are absent from both Hummingbird and the build order**. That includes `Cython`, `gi-docgen` (30 consumers), `python-docutils` (14), `python-sphinx` (12), `python-wheel` (10), `python-build` (8), `python-dbusmock` (8), and `python-setuptools_scm` (7). This hits every desktop, not only `niri-00`.

**Why a full rebuild is not enough on its own.** Fedora specs `BuildRequire` their test suites, and `--nocheck` skips `%check` without a change to `BuildRequires`. The transitive `BuildRequires` closure of the eight `niri-00` packages alone (across edges Rawhide breaks on ABI) adds **640 source packages**. `python-build` alone pulls `filelock`, `pyproject-hooks`, `pytest-mock`, `pytest-rerunfailures`, `pytest-xdist`, `setuptools_scm`, `virtualenv`, and `uv`. That is a Python mass rebuild, not a tier.

**What we pinned instead.** 638 of those 640 exist in Fedora 44 at `python(abi) = 3.14`, the same interpreter Hummingbird ships. (Only `python-roman-numerals` and `python-vcs-versioning` are new in Rawhide's Sphinx chain.) So `mock/hummingbird-ci.cfg` pins Fedora 44 at priority 50 with `includepkgs=python3-*,flit`.
This sits below Hummingbird, so the interpreter, `setuptools`, `pip`, and `pytest` still come from the target. It sits above Rawhide, so 3.14 modules beat 3.15 ones. `includepkgs` blocks Fedora 44 C libraries from the chroot, which protects the soname split in Result 3. With that pin, none of the eight packages or PEP 517 bootstrap tiers has an unsatisfied `python(abi)` `BuildRequires`.

The pin is temporary by design. We must remove it when Hummingbird's `python3` reaches 3.15, or it would build 3.14 modules for a 3.15 target. `tests/test_hummingbird_python_abi_pin.py` checks the priority order, `includepkgs`, and that expiry note.

## Finding 7 — the base-image component audit (#228)

We audited `quay.io/hummingbird-community/bootc-os:latest`. The base image has **262 packages** (a minimal `bootc` OS with the CKI ARK kernel) and ships `NetworkManager` (1.54.3-3.fc43). It ships none of the desktop submodules the editions need. The manifest now stores that audit as data. `components:` in `manifests/hummingbird-desktops.yaml` lists each base-image gap and the edition that needs it. `scripts/validate-hummingbird-catalog.py` fails any commit that drops a required item from `install_packages`:

| desktop | audited components | coverage |
|---|---|---|
| gnome | `NetworkManager-openvpn-gnome`, `NetworkManager-openconnect-gnome`, `NetworkManager-wwan`, `gnome-keyring`, `nautilus`, `xdg-desktop-portal-gnome`, `xdg-desktop-portal-gtk` | all in `install_packages` |
| kde | `xdg-desktop-portal-kde` | in `install_packages` |
| niri | `NetworkManager-tui`, `blueman`, `brightnessctl`, `playerctl`, `pavucontrol`, `gnome-keyring`, `nautilus`, `xdg-desktop-portal-gnome`, `xdg-desktop-portal-gtk`, `SwayNotificationCenter`, `waybar`, `fuzzel` | all in `install_packages` |
| xfce | `greetd`, `gtkgreet`, `cage`, `xdg-desktop-portal-gtk` | `greetd`/`gtkgreet`/`cage` added with this fix |

`greetd`, `gtkgreet`, and `cage` form the XFCE login path on Wayland from `docs/UPSTREAM_PARITY.md`. They were absent from `xfce`, and this fix adds them. `gtkgreet` uses a project recipe (`packages/gtkgreet`), `greetd` builds from `src/hummingbird/greetd`, and `cage` comes from Fedora.
The COSMIC/Niri/DMS COPR suites stay out of the output image (parity rule 1) and build as project recipes. Tideforge test cells for desktop layers on Hummingbird belong in the build pipeline, not the manifest.

## What was NOT verified

Honesty about the limits of this check:

* **We built no RPMs.** 670 source packages need a build farm, not one session. Nothing sits in `r2:bluefin/hummingbird/20251124-x86_64/` yet, and that path serves no repodata now.
* The closure follows `Requires:` only. It omits `Recommends:`, so the real install set is larger; weak deps do not change required packages.
* We skip rich/boolean deps (`(a or b)`) instead of a full solve. Four appeared in GNOME, all optional loaders behind `if`.
* When several packages provide a capability, `choose_provider` picks an exact name match, or else the shortest name. Another rule would shift a few sources.
* `x86_64` only. `aarch64` uses a separate index that we have not measured.
* Result 6 is index arithmetic, not a build. **We made no mock chroot and rebuilt no packages with the Fedora 44 pin**. Every `python(abi)` `BuildRequires` in `niri-00` and the PEP 517 tiers has a Fedora 44 provider for `python(abi) = 3.14`. Recorded matches: `poetry-core >= 2` → 2.3.0, `cython >= 3.2` → 3.2.4, `flit-core >= 3.11 < 4` → 3.12.0, `blinker >= 1.4` → 1.9.0, `cssselect >= 0.7` → 1.4.0. Only a real workflow run can prove `dnf5` resolves that transaction.
* Result 6 computes `python(abi)` reachability with the same `choose_provider` rule, and treats `(A if B)` deps as inert. Every one in this set is `(python3dist(tomli) if python3-devel < 3.11)`, which is false here.
