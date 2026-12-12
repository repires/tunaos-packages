# Tideforge build-once intermediate experiment

**Status:** theory branch only; not proposed for production or merge  
**Experimented:** 2026-08-26  
**Prototype:** `scripts/tideforge-intermediate.py`

## Short answer

Tideforge can compile a useful subset **once per CPU architecture** and wrap that staged filesystem into RPM, DEB, and pacman packages without a second compile. Pure data packages can go further and build once for all architectures.

It cannot safely use one distro-agnostic buildroot for the whole catalog. The repository's native desktop libraries and compositors bind to target ABIs, headers, filesystem layouts, compiler policy, package-generated dependencies, and scriptlets. If we reuse those binaries across all targets, we trade build time for silent ABI and policy failures.

The useful design has **one portable-payload action and cheap target actions for packages and gates**, not one action that removes targets.

```text
checksum-pinned source + portable SDK + architecture
                         |
                         v
              staged filesystem (TFI)
                         |
           +-------------+-------------+
           |             |             |
           v             v             v
       RPM metadata   DEB metadata   PKGBUILD metadata
       + native gate  + native gate  + native gate
```

## What was measured

The current catalog has 45 Tideforge recipes, 37 of them multi-target:

| Build system | Recipes | Multi-target | Initial reuse assessment |
| --- | ---: | ---: | --- |
| custom | 17 | 14 | Mostly target-linked COSMIC/Rust; unsafe by default |
| meson | 7 | 4 | Target-linked C/C++ libraries; unsafe by default |
| cmake | 6 | 5 | Mixed; header/data-only installs may qualify |
| cargo | 5 | 5 | Must prove native dependency and symbol contract |
| go | 5 | 4 | Strong candidate when `CGO_ENABLED=0` and static ELF is enforced |
| data | 4 | 4 | Safe first cohort; architecture-independent |
| autotools | 1 | 1 | `libunwind`; explicitly target ABI-sensitive |

The immediately credible cohort is:

- all four `data` recipes: `dms`, `dms-greeter`, `oversteer-udev`, and
  `wayland-protocols` — one payload total, not one per architecture;
- the four multi-target Go recipes (`danksearch`, `dgop`, `dms-cli`, `uupd`)
  after Tideforge enforces a static/no-CGO contract;
- selected header/icon/data-like recipes after inspection (for example,
  `cli11-devel` and `pop-icon-theme`).

That is 8 high-confidence recipes now, with a few likely additions. It is a
worthwhile fast path, but not a replacement for the native build chains.

## Prototype result

The prototype seals a staged root into a deterministic TFI tar with:

- normalized ownership and timestamps;
- package/source/build-contract identity;
- a path, mode, size, and SHA-256 inventory;
- the complete payload-tree digest;
- for each ELF, `DT_NEEDED` libraries and GLIBC/GLIBCXX/CXXABI symbol versions.

We staged `dms-greeter` once from its checksum-verified upstream source on `x86_64`. The output payload had 868 regular files (957 inventory entries), and two independent seals were byte-identical:

```text
TFI archive SHA-256: 38b24235600b2560c70ac536d32d53ec372fcd4ca4b823e2b1774ce1388c5d6d
Payload tree SHA-256: db46f0b9b6fbb864e58629b8535924831cdc89f4fa0c519a4bae73bd43b95ad7
Targets planned:      el10, ubuntu, debian, opensuse-tumbleweed, arch
Compile per target:   false for all five
```

This proves the byte-reuse boundary for the simplest package class. It does not prove production-native packages, signatures, or installability; the factory gates stay authoritative.

## Why the full “one root per CPU” theory breaks

1. **The buildroot is an ABI input.** A linked binary records its shared libraries and versioned symbols. A build against a newer `glibc`, `libstdc++`, Qt, systemd, PipeWire, or desktop library can emit bytes that fail on older targets. The TFI prototype records these rules so reuse has a mechanical check instead of an assumption.
2. **Library destinations differ.** Current recipes encode `/usr/lib64` for RPM and Debian multiarch paths under `/usr/lib/<tuple>`. A library cannot fit both layouts without a target transform. After a transform, it is no longer the same payload.
3. **Package metadata is native.** RPM dependency generators, `dpkg-shlibdeps`, pacman dependencies, subpackage splits, ldconfig behavior, sysusers/tmpfiles, triggers, and maintainer scripts differ. Tideforge's bug history shows these differences matter (`xfconf` split dependencies and openSUSE ldconfig scriptlets in `scripts/tideforge.py`).
4. **Build policy differs.** Distro compiler flags, debug packages, LTO, Python paths, and Rust/C FFI rules apply to target builds. A portable SDK replaces those policies with a TunaOS ABI policy; it does not remove them.
5. **Install and runtime checks remain per target.** A portable binary can still need different package names or fail target policy. If we skip target roots during checks, we break the promotion contract.

## Proposed eligibility contract

Tideforge may select its portable-payload handler only when all of these hold mechanically:

1. one immutable, digest-pinned SDK/sysroot exists for its architecture;
2. install runs under a normalized `DESTDIR`;
3. the output has no undeclared absolute RPATH/RUNPATH, host paths, or build IDs with nondeterministic input;
4. every ELF's interpreter, `DT_NEEDED`, and symbol-version ceiling fit every target's ABI contract;
5. target adapters change metadata and allowed path maps only; they never compile or mutate ELF content;
6. CI lints, clean-installs, and smoke-tests the native package on every target as today;
7. any target failure moves the recipe back to normal target builds and keeps the gate intact.

The code keeps that decision in the package handler instead of a duplicate manifest rule. `data` is a `noarch` candidate. The Go handler is a per-architecture candidate when its environment sets no CGO. Its output is reusable only after a check proves every ELF has no interpreter and no `DT_NEEDED` entries. Split outputs and all other build systems stay target-native. A build that fails the proof falls back to the normal path and keeps the gate intact.

The action key for this build must omit target ID and native format. It must include recipe, source, and patch digests, architecture, immutable SDK digest, toolchain flags, dependency keys, and reproducibility contract. Target keys for package wrappers then include the TFI tree digest, target contract, renderer, and target-native dependency maps.

## Sensible next experiment

Do not start with GNOME, COSMIC, `libseat`, `xfconf`, or `libunwind`. Start with two cohorts:

1. ship the four `data` recipes from one `noarch` TFI through all three format adapters and run the clean-install and smoke gates;
2. enforce `CGO_ENABLED=0`, static binaries, and an empty `DT_NEEDED` set for one Go recipe, then wrap those per-arch bytes for all five targets.

Measure wall time and cache storage against today's 5-target cells. Only after those pass should we test dynamic binaries built against a lowest-common-denominator SDK.

## Related prior art

- [nFPM](https://nfpm.goreleaser.com/docs/) shows the narrow model: one prebuilt file set wraps into several native package formats. Its docs also note a simpler feature set, which matches the boundary above.
- [Flatpak](https://docs.flatpak.org/en/latest/introduction.html) runs across distros because it defines and ships a runtime. That confirms the portable-runtime model, which is a different product from native OS packages.
- [The glibc dynamic-linker guide](https://www.sourceware.org/glibc/manual/2.44/html_node/Dynamic-Linker-Hardening.html) shows symbol checks with `readelf`; the prototype records those symbol rules in every TFI manifest.

## Non-goals of this branch

- no workflow integration;
- no production publisher or R2 mutation;
- no change to `main` or the accepted RFC 011 default;
- no relaxation of target-native build/install/runtime gates;
- no claim that a generated RPM, DEB, or Arch package is interchangeable.
