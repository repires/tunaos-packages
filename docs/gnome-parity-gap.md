# GNOME desktop parity gap — sailfin / flounder / grouper

Measured 2026-08-11 21:51:17 UTC by `scripts/measure-gnome-parity-gap.py` (tunaos-packages#132). Both checks use live sources: GHCR `amd64` layer sizes (the issue's method, refreshed), and requested package lists from tunaOS manifests against the GNOME desktop contract. Machine-readable result: `docs/gnome-parity-gap.json`.

Reproduce with:

```
scripts/measure-gnome-parity-gap.py
```

## 1. Image size deltas (GHCR, amd64, compressed)

| variant | base | gnome | delta | 2026-07-30 delta (issue) |
|---|---|---|---|---|
| sailfin | 1.52 | 1.96 | +0.44 | +0.16 |
| flounder | 1.14 | 1.75 | +0.61 | +0.33 |
| grouper | 1.87 | 2.32 | +0.45 | +0.32 |
| skipjack | 2.60 | 2.95 | +0.35 | +0.99 |
| albacore | 2.60 | 2.95 | +0.35 | +1.00 |
| yellowfin | 2.53 | 2.88 | +0.35 | +0.99 |
| bonito | 3.27 | 3.96 | +0.69 | +0.70 |
| marlin | 1.36 | 2.10 | +0.74 | +0.68 |
| guppy | 3.34 | 4.90 | +1.56 | +1.76 |

All nine editions rebuilt on 2026-08-10 (config `created` timestamps). EL-family deltas dropped from ~+1.0 GB to ~+0.35 GB when they moved to the native GNOME 50 RPM chain. The non-RPM variants rose from +0.16/+0.33/+0.32 to +0.44/+0.61/+0.45 after the 2026-07-30 fixes in the manifests. Size alone does not separate healthy and thin editions, so the contract below is the gate.

## 2. GNOME contract coverage per variant

### Core (contract + session surface)

| variant | gdm | gnome-shell | mutter | gnome-session | gnome-keyring | gvfs | nautilus | portal-gnome | gnome-settings-daemon | gnome-control-center | portal-gtk |
|---|---|---|---|---|---|---|---|---|---|---|---|
| sailfin | ✔ | ◆ | ◆ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| flounder | ◆ | ◆ | ◆ | ◆ | ◆ | ◆ | ✔ | ✔ | ◆ | ◆ | ✔ |
| grouper | ◆ | ◆ | ◆ | ✔ | ✔ | ◆ | ✔ | ✔ | ◆ | ◆ | ✔ |
| skipjack | ✔ | ✔ | ◌ | ◌ | ◌ | ✔ | ✔ | ✔ | ✔ | ✔ | ◌ |
| albacore | ✔ | ✔ | ◌ | ◌ | ◌ | ✔ | ✔ | ✔ | ✔ | ✔ | ◌ |
| yellowfin | ✔ | ✔ | ◌ | ◌ | ◌ | ✔ | ✔ | ✔ | ✔ | ✔ | ◌ |
| bonito | ✔ | ✔ | ◌ | ◌ | ◌ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |

`✔` explicit in list · `◆` from a listed metapackage (measured) · `◌` from a dnf group (verified at runtime) · `✘` absent from list.

### Apps measured absent from the openSUSE pattern (2026-07-30)

| variant | gnome-bluetooth | gnome-online-accounts | gnome-initial-setup | gnome-disk-utility | fwupd | yelp | orca | search-index | gnome-color-manager | gnome-remote-desktop | gnome-user-docs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| sailfin | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| flounder | ◆ | ◆ | ◆ | ✔ | ◆ | ◆ | ◆ | ◆ | ◆ | ◆ | ◆ |
| grouper | ◆ | ◆ | ◆ | ✔ | ◆ | ✔ | ◆ | ◆ | ◆ | ◆ | ✔ |

`search-index` is `tracker`/`tracker-miners` on dnf/apt and `tinysparql`/`localsearch` on openSUSE.

## 3. Findings

- **Requested lists cover the full GNOME contract.** Every audited variant (`sailfin`, `flounder`, `grouper`, `skipjack`, `albacore`, `yellowfin`, `bonito`) requests all core contract items. Each variant also requests every app from the 2026-07-30 audit. `sailfin` lists apps explicitly (62 names). `flounder` uses Debian's `gnome-core` plus `nautilus` and portals. `grouper` uses `ubuntu-desktop-minimal` plus `gnome-keyring` and `libpam-gnome-keyring`, which the metapackage omits.

- **Images from 2026-07-30 are stale; current images match the reference deltas**. The issue measured `sailfin` +0.16, `flounder` +0.33, and `grouper` +0.32 GB against ~+1 GB. Fixes landed in tunaOS `main` on 2026-07-30/31 (`ce11d21`, `d8ebdf6`), and all nine editions rebuilt on 2026-08-10. Now `sailfin` is +0.44 GB, `flounder` is +0.61 GB, and `grouper` is +0.45 GB. That matches EL-family references (`skipjack`/`albacore`/`yellowfin` at +0.34–0.36 GB after they moved to the native GNOME 50 RPM chain).

- **Remaining gap 1: published apt images have no inventory.** `bootc` does not commit `/var`, so `dpkg-query` is empty on `flounder` and `grouper`. No inventory of installed packages exists to diff. The build gate (`verify-desktop-experience.sh` in tunaOS, `verify-gnome-desktop-experience.py` here) guards apt bases. A build-time list in `/usr` (issue ask 2) would allow direct diffs.

- **Remaining gap 2: `sailfin` lacks a published inventory.** `rpm -qa` works on `sailfin:gnome`, yet no output ships with image metadata. Ask 1 (diff installed packages against `yellowfin:gnome`) has no committed answer. Export `rpm -qa` with image metadata to close this gap.

- **Next candidates: `kde`/`xfce`/`niri` zypper lists stay thin.** Other desktops share this gap: `kde.yaml` lists 3 names, `xfce.yaml` lists 3, and `niri.yaml` lists 2. Their pattern lists need the same explicit components that `sailfin` added to `gnome.yaml` (`tunaos-packages#133` tracks this audit).

## 4. Provenance

- `gnome.yaml`: `b354498ae888` (2026-08-11) — `docs: add references to package sourcing policy (#1319)`
- `gnome-debian.yaml`: `28ac5e8ea9fe` (2026-08-07) — `feat(flatpak): Flathub everywhere, curated preinstall set, and a contract that keeps both (#1062)`

- Registry: GHCR `reachable` at 2026-08-11 21:51:17 UTC.

## 5. Caveats

- Package counts at runtime fail on apt bases because `bootc` omits `/var`. `dpkg-query` is empty inside `flounder:base` and `grouper:base`. Build-time package lists in `/usr` are required to diff apt editions (issue thread, 2026-08-10). Until then, apt rows check the *requested* lists, and tunaOS (`verify-desktop-experience.sh`) checks the *built* image.
- This audit reads tunaOS manifests at their fetched commit, not the commit an image built from. Changes between that commit and the next publish appear on the next run.
- `sailfin:gnome` is the only GNOME edition that builds an ISO end-to-end (`tuna-os/iso-builder#32`). It is no longer the thinnest edition, and `rpm -qa` works on it. A published `rpm -qa` list would make ask 1 checkable.