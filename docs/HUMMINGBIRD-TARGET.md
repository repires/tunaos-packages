# Targeting Hummingbird

This doc states what "build for Hummingbird" means in this repo, with its real data, so we stop re-derivation from version strings. Written 2026-09-02 after a comparison with [projectbluefin/utah-packages](https://github.com/projectbluefin/utah-packages). That repo built GNOME 51 for Hummingbird in far less time than this repo spent. Every number below came from a real `primary.xml`. Reproduce with `scripts/check-hummingbird-installability.py` and `scripts/gap_engine.py --catalog manifests/hummingbird-desktops.yaml`.

**Hummingbird's own documentation is authoritative** over anything here.
When the two disagree, theirs wins and this file is the bug
(<https://hummingbird-project.io/docs/>, <https://gitlab.com/redhat/hummingbird>).

## 1. What Hummingbird is, by ABI

Indexes read 2026-09-02, x86_64 (`primary.xml` sha256 prefixes:
public-hummingbird `5c75eb01881b`, Fedora 44 `c48e47563bbf`, Rawhide
`8daf5868c675`):

| package | hummingbird | fedora 44 | rawhide |
|---|---|---|---|
| glibc | 2.43-8.4.hum1 | 2.43-2.fc44 | 2.44.9000-1.fc46 |
| openssl-libs | 3.5.8-0.1.hum1 (`libcrypto.so.3`) | 3.5.5-1.fc44 (`.so.3`) | 4.0.2-1.fc46 (**`.so.4`**) |
| python3 | 3.14.7-1.hum1 | 3.14.3-2.fc44 | 3.15.0~rc1-1.fc45 |
| perl-libs | 5.42.2-525.hum1 | 5.42.1-523.fc44 | 5.44.0-527.fc45 |
| libxml2 | 2.15.3-0.1.4.hum1 | 2.12.10-6.fc44 | 2.13.9-4.fc45 |
| glib2 | 2.89.3-1.hum1 | 2.88.0-1.fc44 | 2.89.4-1.fc46 |
| harfbuzz | 14.3.1-1.hum1 | 12.3.2-1.fc44 | 14.4.0-1.fc46 |

Two things are true at once, and the 2026-08-06 audit (`docs/hummingbird-desktop-gap.md`, Result 1) saw only the first:

- The packages Hummingbird **rebuilds** (`glib2`, `harfbuzz`, `gcc`, `rust`, `meson`) match Rawhide versions. That is why "30 of 38 core packages match the Rawhide versions" was true.
- The packages that **define the ABI** (`glibc`, `openssl`, `python`, `perl`) come from Fedora 44. Hummingbird applies rebuilt packages on a pinned Fedora release. Its container repo maps `"rawhide"` to `fedora-44.repo` (`redhat/hummingbird/containers`, `images/variables.yml`). Its `mock/mock.cfg` builds from Fedora 44 repos, with Hummingbird Pulp repos at higher priority.

So the build root is **Fedora 44 plus public-hummingbird at higher priority**. That is what Hummingbird builds in, what `utah-packages` builds in, and — since 2026-09-02 — what `mock/hummingbird-ci*.cfg` builds in.

## 2. What the Rawhide root cost

The Rawhide root was not a harmless guess. From our published prefix, `repo.tunaos.org/hummingbird/20251124-x86_64` (index `dacef1b3b4c9…`, 8738 binaries):

```
libm.so.6(GLIBC_2.44)(64bit)   needed by gstreamer1-plugins-good, libavutil-free, zvbi
```

Those three built, signed, and published, yet fail install on Hummingbird because its `glibc` is 2.43. `utah-packages` hit the same issue one soname over (`gnome-shell` built on Rawhide needed `libcrypto.so.4`), and adopted Fedora 44 for its root. The three pins in our old config (`[fedora-44-python]`, `[fedora-44-perl]`, `[fedora-44-mpich]`) added Fedora 44 back piecemeal. Each carried "remove when Hummingbird catches up with Rawhide". It was never going to.

## 3. Does what we publish resolve on Hummingbird?

Consumer images ask this question. `utah-packages` gates its publish on it with an install inside `bootc-os` using only Hummingbird and its factory. Static check on 2026-09-02: roots from `manifests/hummingbird-desktops.yaml`, closure over `public-hummingbird` plus the named repo, nothing pre-installed:

| repositories enabled | gnome roots absent | closure | unresolved capabilities |
|---|---|---|---|
| hummingbird alone | 53 of 58 | 94 | 5 |
| hummingbird + **utah-packages** (Pages mirror, 421 binaries) | 33 | 208 | 185 |
| hummingbird + **tunaos-hummingbird** (8738 binaries) | 3 | 602 | **30** |
| hummingbird + Fedora 44 (if a consumer enabled it) | 0 | 695 | 0 |

Unresolved counts per desktop against our prefix: gnome 30, kde 25, cosmic 9, niri 28, xfce 18. **No desktop resolves today.** `scripts/check-hummingbird-installability.py` prints these blockers:

- the `GLIBC_2.44` leak above (gnome, kde, cosmic all reach it);
- `gdm` needs `gnome50-el10-compat`, an EL10-only package, because `src/gnome-51` is a byte copy of `src/gnome-50` (#537);
- `gtk4` needs `libgstplay-1.0.so.0` and nothing ships `gstreamer1-plugins-bad-free` (#540);
- libraries the closure needs that the chain has not built: `libcanberra`, `evolution-data-server` (`libecal`, `libedataserver`), `webkitgtk6.0`, `libosinfo`, `samba` (`libsmbclient`), `udisks2`, `libvorbis`, `poppler-data`;
- roots in neither repo: `fprintd-pam`, `gnome-disk-utility`, `gnome-user-share`.

Two points matter more than the counts. First, the `utah-packages` row does **not** mean Utah's method fails. Its Pages mirror lags behind Utah's OCI image, and its list matches Bluefin, not our 58 roots. Second, the Fedora 44 row shows the shortcut. A Hummingbird image with Fedora 44 enabled resolves GNOME 50, minus name conflicts (`libxml2` 2.12 vs 2.15).

This factory exists because consumer images do not enable Fedora 44. That row is the ceiling, not the plan.

`scripts/check-hummingbird-installability.py` runs daily (`.github/workflows/hummingbird-installability.yml`), advisory, per arch. It turns into a gate the day a desktop resolves. Since §10 it is also a *ratchet* on the publish path. That ratchet works today: a wave may fix blockers, never add one.

## 4. What utah-packages does differently, and what this repository took

| | utah-packages | tunaos-packages before | after 2026-09-02 |
|---|---|---|---|
| build root | Fedora 44 + public-hummingbird (priority) | Rawhide + hummingbird + three F44 pins | Fedora 44 + public-hummingbird + our prefix |
| recipes | Rawhide dist-git, pinned by commit | Rawhide dist-git, imported at build time | unchanged |
| sources | upstream release tarballs, SHA-512 locked | dist-git lookaside | unchanged (see §6) |
| what gets built | a hand-curated, dependency-first list (193 sources) | the measured runtime closure (670 sources, 18 tiers) | unchanged (see §5) |
| staging | 5 stages, each a local repo for the next | tiers over one topological order, `[local-build]` | unchanged |
| disttag | `.hum1.bfin` (sorts above `.hum1`) | `.bfin1` (sorts below `.hum1`) | unchanged, deliberate: a rebuild never shadows the base |
| publish | OCI image, consumed with `COPY --from` by digest | R2 prefix behind a Worker | unchanged |
| **installability gate** | dnf transaction inside the bootc-os image before publish | none | static checker, daily; container gate is the next step |
| preflight | resolves every recipe's BuildRequires in the real root, as a worklist | `scripts/preflight-buildrequires.py` exists | unchanged |

The root and the gate decide if output works. The rest is scope.

## 5. Why the gap did not shrink when the reference moved

One hypothesis claimed that Rawhide as a reference inflated the closure. Measured, same day, same roots:

| reference | gnome sources to build | kde | cosmic | niri | xfce |
|---|---|---|---|---|---|
| Rawhide (committed) | 301 | 375 | 175 | 297 | 268 |
| Fedora 44 | 311 | 378 | 152 | 306 | 256 |

No. The closure is what the roots need that Hummingbird omits, and Hummingbird ships no desktop stack. Every `cairo`, `gdk-pixbuf`, and `pipewire` is a gap regardless of which Fedora we read `Requires:` from. The reference stays Rawhide, since our recipes come from Rawhide. The binary index from Rawhide best predicts what those recipes build.

`utah-packages` shrank the job with a *narrower contract* (one desktop, Bluefin's list) in the right root, so its output installed. This catalog sets five desktops. That is a scope choice for the maintainer, and §7 makes the case.

## 6. Open, and deliberately not asserted

- **Rawhide recipes on a Fedora 44 root hit floors.** Rawhide specs `BuildRequire` the versions in Rawhide. Hummingbird ships `gcc` 16, `rust` 1.97, and `meson` 1.11 at priority 10 for toolchain floors. Library floors (`pango >= 1.58`, `wayland-protocols >= 1.48`, `gsettings-desktop-schemas >= 51.alpha`) surface in `preflight-buildrequires.py` and enter the build order. That is the cost Utah paid.
- **We must rebuild published `GLIBC_2.44` leaks.** The static check runs on closures and `retained_packages`: served artifacts outside closures that need fixes. We keep `pandoc-cli` until its closure (`ghc-pandoc` and `pandoc-cli`) rebuilds in the Fedora 44 root. If we drop it early, the broken artifact stays published (#557). The checker's `needer_from: published` column flags these leaks.
- **The overlay uses name masks for packages.** DNF's priority filter drops a *name* from lower-priority repos. A Fedora 44 package can need a library whose base package has another soname, so install fails. F44 `fontforge` wants `libxml2.so.2`, while base `libxml2` 2.15 provides `.so.16`. The list had four exclusions: exclude the Fedora name or build against the base. `utah-packages` keeps this list as `HB_EXCLUDE` (`libicu`, `ruby-default-gems`, `gpgme`, `qt6-qtbase`).
- **Upstream sources.** Utah's direct-source flow (fetch release tarball, verify SHA-512, fail closed) is Hummingbird's freshness model. This repo still builds from dist-git lookaside. We leave that as-is; it is separate from installability.
- **The container gate.** The static checker cannot read version bounds or conflicts. Next, we adopt Utah's check: run `dnf --assumeno install` on our roots inside `quay.io/hummingbird-community/bootc-os`. Enable only `public-hummingbird` and our prefix in `verify-package-factory-cell.sh`, and block any wave that regresses it.

## 7. The decision this measurement asks for

tunaOS's hummingbird images pull `ghcr.io/projectbluefin/common` and `ghcr.io/ublue-os/brew` by digest today. `ghcr.io/projectbluefin/utah-packages` ships the same way. It is Bluefin's GNOME 51 for Hummingbird, built by the project tunaOS derives from. To build a second GNOME 51 here on a smaller team has not paid off.

Proposed split, for the maintainer to decide (tracked in the issue for this doc):

- **GNOME on hummingbird: consume `utah-packages`.** tunaOS's `manifests/desktops/gnome.yaml` points at the OCI repo by digest. `src/gnome-51` here stops as a second copy.
- **This factory builds what Utah omits:** KDE, COSMIC, Niri, and XFCE for Hummingbird in the Fedora 44 root. Gated on installability, one desktop at a time, dependency-first.
- **Both factories share the base-image audit** (`components:` in the catalog), so any gap neither builds stays a named gap.

That is the model `utah-packages` proved: right root, one contract, and a gate that tests the consumer install — not a bigger build order.

## 8. Taken, 2026-09-02, and what it measured

Both sides apply the split in §7:

- **tunaOS** (`hummingbird:gnome`): `image-versions.yaml` pins `ghcr.io/projectbluefin/utah-packages` by digest. `Containerfile.el10` bind-mounts its `/repository` at `/run/utah-packages` for the gnome install. The `hummingbird` section of `manifests/desktops/gnome.yaml` enables it as a `file://` repo at priority 4, above `tunaos-hummingbird` (5).
- **This factory**: the same digest sits in `consumed_indexes` on hummingbird (`manifests/package-factory.yaml`). `scripts/oci_repository.py` reads it from the registry (token, manifest, one streamed layer; only `repository/repodata/*` stays). The gap engine counts Utah's binaries as present; the installability walk enables it. `scripts/check-hummingbird-installability-container.sh` runs Utah's `dnf --assumeno` inside `bootc-os`. The catalog's gnome desktop has `consumed_from: utah-packages`, while its roots stay so the audit and gates cover them.

Measured on the rebuild that landed with it (target primary `3f8c4b86…`, utah primary `38da5357…`, 421 binaries counted as present):

| desktop | sources to build, before | after | Δ |
|---|---|---|---|
| gnome | 301 | 248 | −53 |
| kde | 375 | 353 | −22 |
| cosmic | 175 | 115 | −60 |
| niri | 297 | 252 | −45 |
| xfce | 268 | 115 | −153 |
| bluefin (parity set) | 392 | 186 | −206 |
| **build order, packages** | **778** | **664** | **−114** |

Two points. GNOME shrinks least because Utah's 421 binaries match Bluefin, while our 58 roots reach further (`gnome-initial-setup`, `ptyxis`, `gjs`, `nautilus`, and five more still build from `src/gnome-51`). The other four desktops shrink more because Utah ships the shared platform (`gtk4`, `glib2`, `pipewire`, `mesa`, portals), so we stop our own rebuilds of it. The reference stays Rawhide (§5).

Measurement also kept several targets in place (§7's "scope decision"). openSUSE Tumbleweed serves a resolvable index on both arches (`rpm/opensuse-tumbleweed/{x86_64,aarch64}`, 2026-09-02), though no tunaOS manifest consumes it yet (`sailfin`'s niri uses Tumbleweed's own repos). Flat apt repos have both `amd64` **and** `arm64`, so deb targets keep both. EL10, Fedora, and Hummingbird keep `aarch64` legs.

Only `arch`'s `aarch64` fails the bar: no leg, no index, no consumer. We decided to narrow it in a separate PR. `architectures` schedules every Arch cell, and Arch cannot build sibling recipes yet (`dms-cli` needs `dms` and `quickshell`, and `makepkg` has no repo for them). GNOME-on-DEB stayed too: it is its own chain (`manifests/gnome51-deb.yaml`, `docs/gnome51-deb-gap.json`), not the 1-of-9 gap from July.

## 9. What the first legs on this root failed, and why it was not the root

Run 33597624514 (this branch, both arches, 2026-09-02) was the first full build on the Fedora 44 root. Both legs hit the four-hour limit in a healthy state (`x86_64` built 132 and deferred 646; `aarch64` built 189 and deferred 622), with three failures:

| package | leg | what dnf or rpmbuild said | on main's Rawhide root |
|---|---|---|---|
| `langtable` | both | `%check`: `xmllint: command not found` | identical (runs 33580878734, both legs) |
| `python-dbus-next` | aarch64 | builddep: `python3-pytest-asyncio-1.1.0-3.fc44 requires python3.14dist(pytest) < 9`, `cannot install both python3-pytest-9.1.1-1.1.hum1 and python3-pytest-8.4.2-3.2.hum1` | never reached (deferred) |
| `python-aiohappyeyeballs` | aarch64 | same | never reached (deferred) |

**langtable** comes from Fedora's spec use of an undeclared tool: Koji's buildroot has `libxml2`, Hummingbird's does not. Now `src/hummingbird/langtable/` keeps a vendored spec with `BuildRequires: libxml2`, and the build order stops re-imports of it.

**pytest-asyncio** shows the main failure class on this root: a `BuildRequires`-only tool whose Fedora 44 version conflicts with Hummingbird packages. Hummingbird ships `pytest` 9.1.1 (with 8.4.2 and 9.0.3 in Pulp). F44's `pytest-asyncio` wants `< 9`, and mock's `best=1` refuses the older `pytest` and fails. Three options existed:

- `best=0`, which `utah-packages` uses (`dnf builddep` in a container). It solves this silently, yet also selects older `-devel` C packages whose soname the image no longer ships. Rejected: our rule is fail closed.
- `excludepkgs=` for newer `pytest`, like `mock/hummingbird-ci.cfg` uses for `docutils`/`sphinx`. Rejected: that builds consumers against a `pytest` the target lacks.
- build Rawhide's `pytest-asyncio` 1.4.0 (`pytest < 10`) first so `local-build` (priority 1) masks Fedora's copy. Taken: `bootstrap-04` in `manifests/hummingbird-desktops.yaml`, beside the PEP-517 backends that appear only in `BuildRequires`.

This gives the rule: **we build any `BuildRequires`-only tool from Rawhide when its Fedora 44 copy cannot install beside target packages**. `tests/test_the_first_fedora44_legs_taught_two_buildroot_gaps.py` pins both fixes to the chain files.

## 9. Buildroot consumes utah-packages (2026-10-08)

§8 put utah in the gap engine and the installability walk. The mock
buildroot still resolved utah-shipped BuildRequires from Fedora 44.
The build order already excludes what utah ships. Measure-target-gap
counts 421 utah binaries as had. The rest of the rebuild was all in
the root, not in the plan.

`mock/hummingbird-ci*.cfg` now has `[utah]` at priority 11. It sits
between the base (10) and our prefix (12, was 11). Utah wins ties, so
a stale factory RPM can never hide the build utah did. The repo is
`file:///run/utah-repo/repository`. Utah has no HTTP baseurl.

`scripts/materialize-consumed-repo.py` streams the pinned OCI digest.
It fails closed. With `--allow-empty` it writes valid empty repodata
for arches utah does not publish (aarch64 today).

The chain-band workflow caches the tree by pin and mounts it for
the build. Its cache action is commit-pinned to a published release:
an unresolved action reference stops every fan-out shard before the
package build begins. `build-chain.sh` stops a hummingbird config
without the tree. `tests/test_materialize_consumed_repo.py` covers the
extractor, the fail-closed paths, and the empty-repo shape.

## 10. Why the leak outlived the root move, and what now stops it (2026-10-24)

§2 named three packages that leaked from the Rawhide buildroot:
`gstreamer1-plugins-good`, `libavutil-free`, and `zvbi`.
They need `libm.so.6(GLIBC_2.44)`, which Hummingbird's glibc 2.43 cannot provide.
§6 said they "must be rebuilt". The root moved to Fedora 44 on 2026-09-02.
The measurement on 2026-10-24 used the live indexes
(`repo.tunaos.org/hummingbird/20251124-x86_64`, 8822 binaries, utah
`38da5357…` consumed). The prefix still answers:

| capability | needed by, in OUR prefix | class |
|---|---|---|
| `libm.so.6(GLIBC_2.44)(64bit)` | `libavutil-free`, `libavfilter-free`, `zvbi` | `abi_symbol` |
| `libjsoncpp.so.26()(64bit)` | `openxr-libs`, `waybar` | `abi_soname` |

The root was never the whole mechanism. `build-chain.sh --served-nvrs`
treats the published index as the durable record of what exists (#544).
A package from the wrong root has exactly the NVR that the correct root
would produce: the same `%{VERSION}` and `.bfin1`.
Every leg since the move computed the NVR, found it served, and skipped it.
Seven weeks of waves could not fix these packages; no step requested a rebuild.

Three changes, each small, together a closed loop:

1. **The checker classifies each unresolved capability.**
   `scripts/check-hummingbird-installability.py` assigns one of three labels.
   With `abi_symbol`, the index serves the library but not the symbol version.
   With `abi_soname`, it serves another major version.
   With `absent`, nothing serves the name at any version: build that package.

   A rebuild can fix the first two classes, but only for a package from our prefix.
   `--print-rebuild-names` prints exactly those packages.
2. **Do not skip served packages that the target cannot install.**
   `scripts/list-served-nvrs.py --except-names` withholds these names and all binaries from the same source.
   The skip uses the first binary that `rpmspec -q` names for the spec.
   Thus, to withhold `libavutil-free` alone changes nothing if the index still serves `ffmpeg-free`.
   Both chain callers (`publish-build-chain-rpms.yml`, `chain-band.yml`) pass this option for hummingbird.

   On the live index, 5 names withhold 146 NVRs out of 14353 served.
   These are the ffmpeg, zvbi, openxr and waybar source builds.
   Everything else still skips, so legs stay incremental.
3. **A wave that regresses installability does not publish.**
   `publish-rpm-wave.sh` signs and indexes the tree.
   Before `rclone sync` makes it the served index, the publisher checks the exact bytes about to ship.
   It walks `file://…/repo` with `--fail-on-regression` against `docs/hummingbird-installability-baseline.json`.
   A wave may fix blockers, but it may not add one.

   A desktop that resolved must continue to resolve.
   The contract compares sets, not counts.

This is not a green gate: no desktop resolves yet.
The x86_64 counts on this date were: gnome 24 unresolved, kde 24, niri 22, tuna 17, xfce 14, cosmic 10.
A requirement for green would refuse every wave forever.
The baseline records this distance per architecture, with provenance for the indexes used in the measurement.
When the target's own repository changes, refresh it deliberately:

```
scripts/check-hummingbird-installability.py --arch x86_64 --write-baseline
scripts/check-hummingbird-installability.py --arch aarch64 --write-baseline
```

and commit the diff — a baseline that refreshes itself is a gate that
ratchets nothing.

## 11. Native Tuna power and sound closure (2026-10-31)

Image run `tunaOS/41213419115`, job `124573016129`, stops in the
Tuna package transaction. Both the native and Utah TuneD 2.28 packages
need `(rpm-ostree if bootc)`. Commit
`552f03c0fd7fbd62e62d7a1e89c4fa7bb01a291f` in Fedora TuneD dist-git gives
the reason. The bootloader plugin uses rpm-ostree to manage kernel arguments
when the native bootc API `loader-entries set-options-for-source` is not
available. The dependency is real. Do not remove it, fabricate a capability
or drop the power-profile provider.

The Tuna roots now explicitly include the real `rpm-ostree` source.
At commit `daf6d42a0d7c21f60fb770ddd56bd7bf7cab442c`, the Fedora dist-git
spec builds rpm-ostree 2026.3 with its vendored Rust source. The
existing native chain imports and builds it in the Fedora 44 plus
Hummingbird root. The image gets no Fedora binary repository.
The generated order includes its runtime closure and the real BuildRequires
order. It does not assume that a rich dependency became a build root.

Tuna Desktop beta.2 release 2 built in run `41213268502`, but the
publisher refused to sync: `libcanberra` was a new unresolved Tuna
requirement. A signature on the unpublished tree did not publish it. The
baseline stays unchanged. The roots now explicitly include libcanberra and
use the Fedora dist-git spec for it, not the EL10 replacement rules in
`src/deps/libcanberra`. The inspected upstream commit was
`58ede5c70d9f6885b0d5e24695fc50c258ebe5c8`.
The generated chain builds libvorbis before libcanberra and keeps its
real ALSA, GStreamer and PulseAudio backend packages.

The source change is not a package or image qualification receipt.
Native build CI must produce the real RPMs. Then the signed publisher must
pass its unchanged regression gate and serve the new index.
Only then may tunaOS advance its package pin and run image and runtime
qualification. Existing image PR `tunaOS#3885` retains its manual merge
fence and the observed beta.1 pin until that served evidence exists.

## 12. The current utah-packages pin closes Tuna (2026-11-14)

The section 11 blockers came from a stale input, not from a missing build.
The consumed utah-packages pin was `sha256:9cb66729…`, set on 2026-09-02.
Renovate moves the tunaOS pin, but nothing moved this one.

On 2026-11-14, the pin on tunaOS main is `sha256:fc3c1f34…`. That
repository has 2615 binary packages, against 421 in the old pin. Utah
builds them in Hummingbird's own root. They include these packages:

- `rpm-ostree-2026.3-1.hum1.bfin`, the provider for TuneD's
  `(rpm-ostree if bootc)`.
- `tuned-2.28.0-1.hum1.bfin` and `tuned-ppd`.
- `libcanberra-0.30-1.hum1.bfin` with its backends, and `libvorbis`.
- `iw`, which `tuned` needs.

Run `41213268502` measured the old pin, so its gate saw no `libcanberra`.
With the new pin, `scripts/check-hummingbird-installability.py --arch x86_64`
resolves the `tuna` set with zero blockers. dnf gives the same answer.

We used the pinned `bootc-os` base (`sha256:00006de2…`), with
`tunaos-hummingbird` at priority 5 and utah at priority 4. In it, dnf
resolves the full Tuna list of tunaOS. That transaction installs 527
packages. `rpm-ostree`, `libcanberra` and `tuned` come from utah.

This change moves the pin to the tunaOS pin and records a new x86_64
baseline. The aarch64 baseline does not change, because utah has no
aarch64 build. The new pin also adds three blockers outside Tuna:

- `gnome`: `ppp`, which `NetworkManager-ppp` from the target needs.
- `kde` and `niri`: `libIex-3_2.so.31` and `libOpenEXR-3_2.so.31`, which
  `kf6-kimageformats` from utah needs.

These blockers do not come from our packages. The baseline records them,
and also each blocker that the new pin closes. A wave that adds a new
blocker still fails the gate.

This change does not regenerate the build order. A regeneration against
the Rawhide of today adds `glibc`, `openssl`, `llvm` and `python3.15`.
That drift is for the scheduled drift review, not for this change. The
order keeps `rpm-ostree` and `libcanberra` as the fallback if utah drops
them. Images prefer utah at priority 4.

To publish Tuna Desktop beta.3, dispatch `publish-build-chain-rpms.yml`
with `cells=hummingbird-x86_64` and `tiers=local-00`. That leg builds
only `src/hummingbird/tuna-desktop`. Its buildroot uses the new utah pin,
and its gate compares against the new baseline.

## 13. Published to GHCR with ORAS, the utah-packages shape (2026-12-02)

The owner directed on 2026-12-02: "we publish to ghcr oras not r2". The owner
also said "utah-packages is successful, so we should follow its lead". The
hummingbird-x86_64 cell therefore moves to the ORAS lane of
`publish-build-chain-rpms.yml`. The image is
`ghcr.io/tuna-os/tunaos-packages:hummingbird-x86_64`, pinned by digest, and
tunaOS bind-mounts it as it does utah-packages.

| Rule | Where |
|---|---|
| The image has two layers. `layers[0]` holds only `repository/repodata`. `layers[1]` holds the whole tree. This is the layer contract of utah-packages. | `oras_distribution.py prepare --metadata-layer` |
| The repository holds one current build of each package, without debuginfo or debugsource. Each wave replaces the builds that it supersedes. | `select-current-rpms.py` |
| The first image comes from a one-time seed. The seed is the R2 tree as served, plus one finished build, signed with cosign. It runs only when the cell has no tag. | `distribution=oras-bootstrap`, `bootstrap-oras-rpm-seed.sh` |
| After the seed, each publish starts from a verified seed digest. A publish never falls back to R2. | `distribution=oras`, `publish-oras-rpm.sh` |

Measured on 2026-11-14 on `hummingbird/20251124-x86_64`: 14,321 RPMs and 32 GB.
The newest build of each (name, arch) without debug packages is 6,284 RPMs
and 6.8 GB. That fits one layer under the 9 GB policy, so the tree layer is
not split. The 32 GB tree did not fit: a `podman build` of it filled the
runner disk (run 43641087208).

The build stays in the build chain, on the 16-vCPU runs-on pool. One hosted
leg built only 79 of the 209 packages in `layer-00` in 4.5 hours (run
46895998535).
