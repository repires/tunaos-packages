# Desktop Parity Audit & Contract Specifications

This document defines the desktop parity rules, contract specifications, and check tools for [tuna-os/tunaos-packages#133](https://github.com/tuna-os/tunaos-packages/issues/133).

## Context & Problem Statement

An audit of 37 published images showed that **24 editions were too small or did not have expected desktop packages**:
- **`marlin` non-GNOME editions (`marlin:kde`, `marlin:cosmic`, `marlin:niri`, `marlin:xfce`)**: No-op builds produced 1.51 GB images with zero session files. (`marlin:kde` has 338 packages; `marlin:base` has 480; `marlin:gnome` has 631.)
- **`flounder` cosmic/niri editions (`flounder:cosmic` 0.73 GB, `flounder:niri` 0.71 GB)**: Smaller than `flounder:base` (1.11 GB) without core session parts.
- **`sailfin`, `flounder`, and `grouper` across all desktops**: Lists used RPM/DNF names, so `apt` and `zypper` ignored unresolved names and installed incomplete desktops.

Size alone does not separate missing packages from valid differences, such as EL-family XFCE on Wayland or Fedora XFCE on X11.

## Desktop Experience Contracts & Validation

Every target desktop across RPM, DEB, and openSUSE must pass package contracts and verification tools before we publish images.

### 1. GNOME Desktop Contract
[`docs/gnome-desktop-contract.md`](./gnome-desktop-contract.md) defines the contract, and [`scripts/verify-gnome-desktop-experience.py`](https://github.com/tuna-os/tunaos-packages/blob/main/scripts/verify-gnome-desktop-experience.py) checks it.
Required packages:
- `gdm`
- `gnome-keyring`
- `gnome-session`
- `gnome-shell`
- `gvfs`
- `mutter`
- `nautilus`
- `xdg-desktop-portal-gnome`

### 2. Contract Enforcement Rules for All Desktops
1. **Fail on unresolved package names**: Image builds for Debian/Ubuntu (`apt`), openSUSE (`zypper`), and EL/Fedora (`dnf`) must fail on any unresolved package.
2. **Published package inventory**: Every edition build must export its installed package list (`rpm -qa` / `dpkg-query -W`) with image metadata so we can diff parity.
3. **Session and portal checks**: Every desktop edition must ship valid session entries in `/usr/share/wayland-sessions/` or `/usr/share/xsessions/`, display managers, and XDG desktop portals.

## Status & Action Plan

1. **`marlin` non-GNOME and `flounder` cosmic/niri**: Mandatory package checks now fail builds when session files or required desktop roots are absent.
2. **Package name maps (`zypper`/`apt`)**: Maintainers audit and update the cross-base package lists across DNF, APT, and ZYPPER definitions in `manifests/`.
