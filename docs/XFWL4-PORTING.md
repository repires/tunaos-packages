# Porting Wayland XFCE to every TunaOS base

TunaOS must not ship X11 on any image. Today `xfce` runs on X11, except on EL10. This survey records what each ecosystem needs, measured against real base images, not assumed.

## The finding

> **CORRECTION (measured, 2026-07-19).** An earlier version claimed every distro needs only one package. That was wrong because it relied on package *presence* without a real build. A build on Fedora 44 fails.

```
Package dependency requirement 'libxfce4kbd-private-3 >= 4.21.4'
  could not be satisfied.
Package 'libxfce4kbd-private-3' has version '4.20.2',
  required version is '>= 4.21.4'
```

> **`xfwl4` 4.21.0 needs the XFCE 4.21 libraries, and every base except Gentoo ships 4.20.x.** The corrected position is below.

**Only Gentoo needs nothing. Every other base needs the XFCE 4.21 core libraries plus `xfwl4`**. That matches what EL10 builds today, not the one-package job this document first described.

XFCE 4.20 added upstream Wayland support, and that part holds. Every base ships 4.20 or newer, their `xfce4-panel` links `libgtk-layer-shell` and `libwayland-client`, and all include `greetd`, `gtkgreet`, and `cage`. Those measured facts stay valid.

They do not show that `xfwl4` *builds* against 4.20. It does not. The compositor tracks the 4.21 series, and its `-sys` crates check for `>= 4.21.4` via `pkg-config`. Thus 4.20.x libraries fail before compile starts. Package presence never proves version fitness; only a build does.

So this is not "port a 20-package desktop stack to five ecosystems", as EL10 needed. EL10 ships no XFCE at all, so `build-order-xfce.yml` builds the full stack. Everywhere else, new builds would ship duplicates of distro packages.

`xfwl4` is the gap because it is a new Rust/Smithay compositor that only Gentoo and AUR carry.

## Survey

Measured from the base images in `.github/build-config.yml` (tunaOS repo).

`libxfce4ui` version decides the work, since `xfwl4` needs `>= 4.21.4`:

| Base | libxfce4ui | Meets xfwl4 >= 4.21.4 | Consequence |
|---|---|---|---|
| Gentoo | **4.21.9** | ✅ | nothing to build — xfwl4 also in tree |
| Fedora 44 | 4.20.2 | ❌ | needs 4.21 core libs + xfwl4 |
| Debian trixie | 4.20.1 | ❌ | needs 4.21 core libs + xfwl4 |
| Ubuntu resolute | 4.20.2 | ❌ | needs 4.21 core libs + xfwl4 |
| Arch / openSUSE | 4.20.x | ❌ | needs 4.21 core libs + xfwl4 |
| EL10 | (ours) | ✅ | already builds the whole stack |
| Fedora ELN | (ours) | ✅ | composes no XFCE; builds whole stack (build-order-xfce.yml) |

Fedora measurements come from a real build; Debian/Ubuntu from `apt-cache policy libxfce4ui-2-dev`; Gentoo from `packages.gentoo.org`.

### What "4.21 core libs" means — measured on Fedora

A build on `fedora:44` narrows it to **three packages**, each present for a crate probe:

| Crate | Probe requirement | Fedora ships | We build |
|---|---|---|---|
| `xfconf-sys` | `libxfconf-0 >= 4.21.2` | 4.20.0 | **xfconf 4.21.2** |
| `libxfce4kbd-private-sys` | `libxfce4kbd-private-3 >= 4.21.4` | 4.20.2 | **libxfce4ui 4.21.7** |
| — | — | — | **xfwl4 4.21.0** |

Result: `xfwl4-4.21.0-1.fc44.x86_64.rpm`, EXIT=0.

We leave out two packages on purpose, and those reasons apply elsewhere:

- **`libxfce4util`** — our spec builds 4.20.1, *older* than Fedora's 4.20.2. That would downgrade the distro package.
- **`libxfce4windowing`** — Fedora's 4.20.4 passes every probe, so our build would replace a distro package with no gain.

EL10 builds the full stack because EL10 ships none of it. A distro with half the stack needs only the pieces below a version floor. We cannot copy EL10's tier list wholesale. Each per-distro set must come from probes, which means we must run builds.

Those packages keep the distro's names, so TunaOS ships a *newer* XFCE core than the distro. `dnf` and `apt` treat that as an upgrade (`4.21.9 > 4.20.2`), not a conflict. Still, TunaOS must maintain those libraries on that base until the distro reaches 4.21 or 4.22.

Each non-Gentoo base faces that choice: carry the 4.21 core, or wait for the distro. The first draft of this doc hid that trade.

### Original per-base capability survey (unchanged, still accurate)

| Base | Variant(s) | XFCE | panel is Wayland-capable | greetd | gtkgreet | cage | rust | **xfwl4** |
|---|---|---|---|---|---|---|---|---|
| Fedora 44 | bonito, bonito-rawhide | 4.20.3/4.20.7 | ✅ | 0.10.3 | 0.8 | 0.3.1 | 1.96 | ❌ **build** |
| Debian trixie | flounder | 4.20.2/4.20.4 | ✅ | 0.10.3 | 0.8 | 0.2.0 | 1.85 | ❌ **build** |
| Debian sid | flounder-sid | ≥ trixie | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ **build** |
| Ubuntu resolute | grouper | 4.20.4/4.20.7 | ✅ | 0.10.3 | 0.8 | 0.2.1 | 1.93 | ❌ **build** |
| Arch | marlin | 4.20.4/4.20.7 | ✅ | 0.10.3 | `greetd-gtkgreet` 0.8 | 0.3.1 | 1.97 | ⚠️ AUR `xfwl4-git` |
| openSUSE TW | sailfin | 4.20.4/4.20.7 | ✅ | 0.10.3 | 0.8 | 0.3.1 | 1.97 | ❌ **build** |
| Gentoo | guppy | 4.21.2 | ✅ | in tree | 0.8 | in tree | ✅ | ✅ **`xfce-base/xfwl4` 4.21.0** |
| EL10 | yellowfin, albacore, skipjack | ✗ none | — | COPR | packaged here | base | ✅ | ✅ packaged here |

"panel is Wayland-capable" means `xfce4-panel` depends on `gtk-layer-shell` **and** `wayland-client`, checked per base:

- deb: `apt-cache depends xfce4-panel` → `libgtk-layer-shell0`, `libwayland-client0`
- Arch: `pacman -Si xfce4-panel` → `gtk-layer-shell`
- openSUSE: `zypper info --requires` → `libgtk-layer-shell.so.0`, `libwayland-client.so.0`
- Fedora: `dnf repoquery --requires` → same two

## Work per ecosystem

Ordered by impact. User-facing X11 images today are **bonito (+rawhide)** and **flounder**. `grouper`, `marlin`, `flounder-sid`, and `sailfin` are experimental (`tunaOS#641`), so they do not ship X11 to users yet.

### 1. Gentoo (guppy) — zero packaging

`xfce-base/xfwl4` 4.21.0 is in the Portage tree. Its `keywords` are empty (unkeyworded), so it needs an entry in `package.accept_keywords` to install. That is a manifest change in `tunaOS`, not work here.

`guppy` has **no `xfce` flavor** (`base`, `gnome`, `kde` only), so this adds a flavor instead of a migration off X11.

### 2. Fedora (bonito, bonito-rawhide) — reuse the RPM we have

`build-order-xfce-fedora.yml` and `mock/fedora-44-ci.cfg` exist. One package, one tier. `build-xfce-distributed.yml` blocks this because it hardcodes the `centos-stream-10` mock runner and per-tier job blocks.

### 3. openSUSE (sailfin) — reuse the RPM, adjust macros

Same spec, different macros. Expect differences in `BuildRequires` (`pkgconfig(...)` is portable; bare `-devel` names are not), `%license` macros, and `%{?rhel}` conditionals that must stay false. Skeleton: `packaging/opensuse/`.

### 4. Debian + Ubuntu (flounder, flounder-sid, grouper) — one `.deb` source

All three use one source package. Skeleton: `packaging/debian/`.

### 5. Arch (marlin) — PKGBUILD — built, measured

AUR `xfwl4-git` tracks git, not the `4.21.0` release. We package our own, pinned to the exact commit of our RPM and `.deb`, so every variant ships the same compositor.

A real `makepkg` build in an Arch container (`xfconf` and `libxfce4ui` installed via `pacman -U` first) confirmed the same three-package set as Fedora:

- `xfconf` 4.21.2-1 — `makedepends` needed `glib2-devel` plus `glib2`: `glib-genmarshal` lives in `-devel`, and meson's `glib-2.0` probe needs it at configure time.
- `libxfce4ui` 4.21.7-1 — same `glib2-devel` fix in advance.
- `xfwl4` 4.21.0-1 — built clean once both packages installed; `pkg-config --modversion libxfconf-0` and `libxfce4kbd-private-3` matched both probes before `makepkg` ran.

Unlike Debian and Fedora, Arch's `libxfce4util` ships a `.vapi` (not only a `.gir`), so we kept `vala` enabled — one less workaround than the other two.

`makepkg` builds with network access, so `cargo fetch` gets `xfwl4`'s `smithay` dependency from git without a vendor tarball.

## What makes xfwl4 harder than a normal Rust package

These rules come from `xfwl4.spec` and apply to **every** ecosystem, so each skeleton must satisfy them:

1. **`resources/xfce-wayland-protocols` is a git submodule.** It holds XFCE protocol XML for Wayland, absent from the release tarball. Unpack it to `resources/xfce-wayland-protocols/` because the build uses that relative path.

2. **Vendor Cargo dependencies.** `Cargo.toml` pulls `smithay` from git, so offline builds fail. The RPM uses `vendor.tar.gz` plus `.cargo/config.toml` to redirect `crates.io` and `smithay`. Debian and Arch need the same setup.

3. **Upstream added the `udev` cfg gate in commit `5c2802c`.** We no longer need `0001-fix-dma-cfg-gate-for-udev-backend.patch`. `wlr_screencopy.rs` now gates `dma` behind `#[cfg(any(feature = "udev", feature = "winit"))]`.

4. **Feature flags are not default.** Build with `--no-default-features --features udev,egl,xwayland,smithay/renderer_pixman,smithay/renderer_gl`.

5. **Set `GETTEXT_SYSTEM=1`.** Without it, `gettext-sys`'s `build.rs` builds GNU `gettext` and fails to link `libintl_gettext`. On `glibc` targets, `gettext` lives in `libc`, so we need no link flag.

6. **`RUSTFLAGS="-C relocation-model=pic"`.**

## Status

Skeletons in `packaging/` are **scaffolds, not verified builds**. They encode the rules and dependency names above, and each still needs a real build. None has built yet.
