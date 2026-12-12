# TunaOS Package Factory

This repository is the source-controlled package factory for TunaOS. It builds
and signs packages in GitHub Actions, tests them against declared distro
targets, and publishes only validated repositories to Cloudflare R2.

## Supported targets

| Target | Format | Repository | Status |
|---|---|---|---|
| EL10 | RPM | rpm-md | supported |
| Fedora ELN | RPM | rpm-md | supported |
| Ubuntu 26.04 Resolute (`ubuntu`) | DEB | APT | supported foundation |
| Ubuntu 24.04 Noble (`noble`) | DEB | APT | supported; index pending first publish |
| Debian Sid | DEB | APT | supported foundation |
| openSUSE Tumbleweed | RPM | rpm-md | supported foundation |
| Arch | pkg.tar.zst | pacman | scaffold |
| Gentoo | gpkg | Portage binhost + overlay | supported foundation |

The authoritative target and R2-path contract is
[`manifests/package-factory.yaml`](https://github.com/tuna-os/tunaos-packages/blob/main/manifests/package-factory.yaml).

## One contract, one build engine per target

All targets share the contract; each target keeps its own engine. A package counts only when it builds in **its target's own root** and installs from the staged repo on **that target**. If it touches a session, it must also start one. We never repackage binaries from one target for another. The build root is an ABI input, so binary reuse across roots gives silent ABI bugs. We measured this twice (`docs/experiments/tideforge-universal-intermediate.md`, and the `GLIBC_2.44` leak in `docs/HUMMINGBIRD-TARGET.md` §2).

| Target | Engine | Root | Runtime gate |
|---|---|---|---|
| EL10 | mock + native specs (`src/gnome-5x`, `src/deps`, `src/xfce-wayland`) | `centos-stream-10-ci` (+CRB, EPEL as build inputs) | clean-install cell (the Lima/GDM boot workflow `build-gnome50-verify.yml` was retired in #430) |
| Fedora | mock + native specs | `fedora-44-ci` | clean-install cell |
| Fedora ELN | mock + native specs / Tideforge | `fedora-eln-ci` | clean-install cell |
| Hummingbird | mock + Rawhide dist-git imports | Fedora 44 + public-hummingbird by priority (`hummingbird-ci*.cfg`) | static installability walk + `dnf --assumeno` inside the pinned bootc-os image |
| Ubuntu, Debian | Tideforge → `debian/` + container build | the target's own container | clean-install cell; session smokes declared, not yet implemented |
| openSUSE Tumbleweed | Tideforge → spec + zypper build | Tumbleweed container | clean-install cell |
| Arch | Tideforge/native PKGBUILD + makepkg | archlinux container | clean-install cell |

What every engine shares — and what "one contract" means:

- **the roots**: a desktop manifest names what a tunaOS image installs. The gap engine measures the closure against the target's own index.
- **the gates**: install from the staged repo on the target, then run the installability check. Next, run the consumer install inside the target's image (`Hummingbird` today; others follow).
- **the status board** (`docs/FACTORY-STATUS.md`): built versus needed per target and architecture, from live indexes. Empty targets report their empty state.
- **the promotion rule** below.

We leave two things out of this factory on purpose. We consume **GNOME on Hummingbird** from `projectbluefin/utah-packages`, pinned by digest in `consumed_indexes` on the hummingbird target. We count its binaries as present and never rebuild them (`docs/HUMMINGBIRD-TARGET.md` §7-8).
**`tromso` and `brussels`** (KDE and XFCE on `freedesktop-sdk`, BuildStream) are full OS images built in their own repos. They belong to tunaOS's family, not as package sources here.

A target qualifies only with a build leg, a served index, and a consumer. On 2026-09-02, every declared architecture except `arch`'s `aarch64` met that bar. That target has none of the three. We wait to narrow it until the Arch engine can stage sibling recipes at build time, since `architectures` schedules every Arch cell. `openSUSE` meets the first two and waits on a consumer.

## Asking for a desktop on a target

The deliverable is a stack, not a repo. `scripts/request.py` is the front door. It measures distance to a desktop in ordered stages: first the packages that tunaOS's `desktop` gate needs, then what the image installs, then the tail:

```
just want "gnome 51 on hummingbird"              # what it would build
just want-measured "gnome 51 on hummingbird"     # distance to a working stack
```

Order matters more than count. On 2026-08-28, the hummingbird index served 580/673 of the build order and 3/10 packages that a GNOME session needs. A loop that reports only the first number spends waves while `gdm` and `gnome-shell` stay absent.

Whether it BOOTS is tunaOS's question, not this repo's. `.github/green-criteria.yml` there defines green as: build, ship the desktop, and boot under QEMU to emit `TUNAOS_DESKTOP_CONTRACT_OK`. This side answers the negative that wastes whole runs: while the contract stage stays open, an image build cannot boot into a session.

For the bringup loop on a host that keeps state between tries, see [WARM-BUILDER.md](WARM-BUILDER.md). For the design, see [RFC 012](rfc/rfc012-request-driven-convergence.md).

## Upstream source policy

Bluefin, Aurora, Fedora dist-git, and other upstream projects are inputs for source and metadata only. Before you import a package, record its upstream commit or tag, license, patches, and target fit. TunaOS rebuilds the package itself; it never enables an upstream COPR, PPA, or binary repo in a built image.

[`UPSTREAM_PARITY.md`](UPSTREAM_PARITY.md) holds the Bluefin, Aurora, and Zirconium parity list and delivery order.

## Promotion contract

Every candidate must build in its target root, pass tests, install from the staged repo, and pass a smoke test if it affects a session. Only then may CI sign and promote it to the stable R2 path. ORAS is for immutable source, SBOM, and provenance bundles, not as the
live DNF/APT/Pacman endpoint.

CI also publishes the promoted index as an OCI image, one tag per build-chain cell (`ghcr.io/tuna-os/tunaos-packages:gnome50-el10-x86_64`). Its `/repository` directory holds the signed RPMs and repodata from R2, cosign-signed by digest. That is the **image build's** input, not the live endpoint. tunaOS pins the digest in `image-versions.yaml` and mounts `/repository` as a `file://` repo for the desktop install, as with `projectbluefin/utah-packages` on `hummingbird:gnome`. A digest pins the exact index for an image build, so a bucket sync cannot move under it. Installed systems read `https://repo.tunaos.org` (maintainer rule 2026-09-03: no more COPR, build in GitHub like `utah-packages`; #673).

### What enforces this today

The unified factory from RFC 011 (`docs/rfc/rfc011-unified-gap-driven-factory.md`) enforces this in two workflows:

- **`package-factory.yml`** is the single planner and gate. It maps changed paths to `(package | native family, target, architecture, release track, engine)` cells (or the full ~300-cell matrix on `main` and schedules). On PRs, cells hit only by shared code (factory scripts, cell workflow, `build-chain.sh`, format adapters, target contracts) rotate. Each push builds `PACKAGE_FACTORY_ROUND_ROBIN_SIZE` cells (default 3; `0` builds all) by run number. Cells whose own recipe, manifest, or sources changed always build. Pushes to `main` build all cells.
- **`package-factory-cell.yml`** is the single build boundary. It computes a content-addressed key from exact inputs and restores exact output from cache (with byte checks). On a miss, it builds fresh: render or import native specs, fetch checksum-locked sources, and build in a clean root. Only declared dependencies are in that root. Then it lints artifacts, stages them in an ephemeral repo, clean-installs in a second container, and runs the smoke check.

Tumbleweed containers for builds, lint, and clean installs refresh native repos and run `zypper dup --no-allow-vendor-change` before they add factory repos or install dependencies. A container image can hold newer runtime libraries than the repo snapshot. An isolated install can fail on exact runtime/devel version pairs. The native update keeps that baseline consistent. It does not change recipe version rules or accept broken deps. Factory repo priorities and package checks stay intact.

Two engines build payloads inside that boundary. `tideforge` cells build one recipe from `packages/<name>/package.yaml` per target and arch. `build-chain` cells build a full native-spec family (EL10 GNOME backports, Wayland XFCE, Hummingbird desktop closure) from a tiered `build-order*.yml` manifest on both arches — see `manifests/package-builds.yaml`.

Because a desktop family is too large for one CI job, the factory converges across runs:

- Nightly runs (12:00 UTC) build hummingbird cells; weekly runs (Sunday 03:00 UTC) build every `build-chain` family. Idle families still rebuild so defects surface instead of false greens. Each schedule has its own concurrency group, so merges never cancel it (#480).
- A cell that hits the 6-hour limit uploads a `<cell>-partial` artifact. The next run restores it (`scripts/restore-partial-chain-output.py`) and skips packages whose exact NVR exists.
- One drift workflow (`gap-drift.yml`, in place of per-target copies) checks each gap against live indexes on change. It opens a PR that adds new work and *removes* work the distro caught up on.

`scripts/factory-status.py` records the result — built versus needed per target and arch, from live indexes — in `docs/FACTORY-STATUS.md` daily. A trend layer also measures progress. Each run diffs against the last merged report and tracks per-target deltas and idle days from JSON history. It flags any vanished package as **REGRESSED** (which caught the #519 wipe on run one) and alerts when refreshes stop.

`scripts/render-factory-site.py` publishes that status as a GitHub Pages site (`pages.yml`) so anyone can read it without a checkout. The page is a VIEW, never a second source. It reads only `docs/factory-status.json`, `manifests/package-factory.yaml`, and `manifests/package-builds.yaml`. It names unmeasurable targets with reasons, and flags stale data in its header. It deploys when data changes, not on a cron, because bot PRs land at unpredictable times.

The site also hosts a **package browser** for `repo.tunaos.org` itself. It answers "what sits in the repo now?" without the old step to trust the repo in `dnf` first. `scripts/snapshot-repo-contents.py` reads every `published_index` through the same format-neutral index layer and URLs that package managers use. The page cannot show absent packages or hide live ones. It records unreadable indexes with reasons instead of drops (silent drops masked #519), and one dead prefix does not block deploy. This half runs on a timer because its source lives outside git.

Four checks from the `sandogasa` toolset (`SANDOGASA-ADAPTATIONS.md`) guard the build loop. They use `scripts/repo_index.py` so RPM, DEB, and pacman get equal treatment with their own version rules. `scripts/preflight-buildrequires.py` checks before dispatch whether a build order can build and install. `scripts/check-published-hygiene.py` audits served prefixes for duplicates, name fights, and file conflicts. Every publish path (`rpm`, `deb`, `pacman`) blocks any wave that breaks resolution (`check-reverse-deps.py`, `check-index-regression.py`).

Both build chains write buildroot manifests so red runs diff against the last green one (`scripts/diff-buildroots.py`). `tests/test_target_tooling_parity.py` checks this per-format parity in CI.

For Hummingbird, the publisher checks installability after it signs and indexes the wave, before `rclone sync` makes that index public. `scripts/check-hummingbird-installability.py --fail-on-regression` walks the new tree. It rejects any wave worse than `docs/hummingbird-installability-baseline.json`. This is a ratchet, not a green gate: no Hummingbird desktop resolves yet. It checks before sync exposes the wave.

The same walk flags packages in the index that fail install on the target. The chain's served-NVR skip no longer marks them as built, via `list-served-nvrs.py --except-names`. The chain then rebuilds ABI leaks in the right root, and waves no longer skip them (#629).

### What the gate does not cover

We record this here on purpose. Implicit gaps in gates read as full coverage, which causes the exact failure we want to stop.

| Not covered | Scope | Why |
| --- | --- | --- |
| Runtime/session gates | all recipes | The 12 gate types the target-queue manifests declare (`greetd-login`, `*-session-smoke`, `selinux-enforcing`, …) are not implemented — see `TIDEFORGE-READINESS.md` and RFC 011 Phase 3. The install + smoke check above is the deepest automated gate today. |
| Staged install against the full desktop closure | `build-chain` families | The clean-install verify resolves from the target's system repositories, the published factory index, and the cell's own artifacts. A root package whose runtime closure is not yet fully published can pass build + lint while its desktop cannot yet be assembled — `docs/FACTORY-STATUS.md` is the honest ledger of that distance. |

The old trap — a package directory with no matrix entry — is now a CI failure. The full plan runs every recipe for every target in `package.yaml` (289 tideforge cells and 12 build-chain cells at write time). Catalog tests (`tests/test_catalog_completeness.py`) check that every package has a catalog entry and payload on disk.

**Publication to R2 stays manual.** We removed `promote-to-prod.yml` and `promote-gnome49-to-prod.yml` from `main` after the GNOME wipe (`INCIDENT-repo-wipe-gnome.md`). Today's publishers (`publish-tideforge-rpms.yml`, `publish-tideforge-debs.yml`, `publish-tideforge-arch.yml`, `publish-tideforge-gentoo.yml`, `publish-build-chain-rpms.yml`) use `workflow_dispatch` only for curated waves. A human names the wave, the job promotes only cells the factory gate covered, and a verify job installs from the *served* index (`scripts/verify-published-wave.py`) before success. #484 tracks a single promotion step behind the factory gate. Until then, any non-manual trigger for publication breaks contract.

When automated promotion returns, it must depend on the factory gate instead of its own "green" check. Two hard rules come from past failures:

- Never add `paths`-filtered jobs to branch protection's required checks. PRs outside those paths never run them, so the branch hangs forever (#128, #130).
- Never gate on a workflow result that allows skipped jobs. A skipped gate is not a passed gate.

## Package layout

New work should use this shape:

```text
packages/<name>/
  source.yaml             # upstream URL, revision, license, checksum
  rpm/<target>/*.spec     # RPM packaging and patches
  debian/                 # Debian packaging
  arch/PKGBUILD           # Arch scaffold when supported
  opensuse/*.spec          # openSUSE scaffold when supported
```

We migrate `src/` packages in steps. They stay as build inputs until we move their directories without a change to the published NVR.

## Target-native overlays

Source graphs can stay shared, yet package metadata and fixes cannot. The GNOME queue in `manifests/target-queues/gnome.yaml` keeps EL10 bootstrap specs and SELinux fixes in RPM. Meanwhile, Debian Trixie and Ubuntu build DEB packages on their own.

## Tideforge: experimental single-recipe workflow

Tideforge runs alongside the native RPM and DEB chains. Those native chains remain the release path until Tideforge outputs match and pass the same build, install, and runtime gates.

Use `packages/_template/package.yaml` as the single author-maintained recipe. `scripts/tideforge.py` checks the recipe, prints its build plan, and outputs RPM or Debian files:

```bash
python3 scripts/tideforge.py validate packages/my-package/package.yaml
python3 scripts/tideforge.py plan packages/my-package/package.yaml --target el10
python3 scripts/tideforge.py render packages/my-package/package.yaml --target ubuntu --output out/ubuntu
```

Recipes inherit every architecture declared by each target unless their optional
top-level `architectures` mapping narrows admission for that target:

```yaml
targets: [arch]
architectures:
  arch: [x86_64]
```

Each key must name a target in the recipe's `targets`.
Each value is a list of unique architectures from that target.
The list cannot be empty.
An omitted target keeps all its architectures.
Factory discovery and the Arch publisher use the same rule.

Without `--arches`, the publisher builds each recipe for its admitted architectures.
It publishes each architecture that has a build.
An explicit choice must support all selected recipes.
The publisher rejects an unsupported choice; it does not skip a package.

Each row for publication has a `packages` field.
The field lists the recipes built for that architecture, separated by commas.
The verifier uses that field, not the global input.
For `gdm,greetd`, x86_64 verifies both packages.
ARM verifies only greetd when GDM admits x86_64.

Before you add a native dependency name or promote a recipe, test it in the target container. This resolves recipe capabilities (like `dbus-dev`) to native package names against live repo metadata without host installs:

```bash
python3 scripts/probe-target-dependencies.py packages/my-package/package.yaml --dry-run
python3 scripts/probe-target-dependencies.py packages/my-package/package.yaml --target el10
python3 scripts/probe-target-dependencies.py packages/my-package/package.yaml --json
```

The tool emits files per target because package managers need them, while maintainers edit a single recipe. Target overrides cover only dependency or build rules that cannot stay portable.

Use `outputs.arch` for pacman metadata. Set `conflicts`, `replaces`, and `backup`
to lists. Tideforge emits these as PKGBUILD arrays. These fields do not change
RPM or Debian relations.

`tuna-desktop` conflicts with and replaces `roost`. Its `backup` list names
`etc/pam.d/tuna-lock` and `etc/pam.d/roost-lock`. Use exact relative paths from
`files.common`. Do not repeat paths. Absolute paths, traversal, whitespace and
glob patterns are invalid.

`outputs.arch.options` carries native makepkg options such as `!lto`.
For native install/upgrade hooks, declare
`outputs.arch.install_script: {path: packages/NAME/NAME.install, sha256: HASH}`.

Keep the file inside its recipe's directory. Use regular UTF-8 text.
Tideforge rejects symlinks, traversal and payloads with a different hash.
It copies the file into `NAME.install` and sets PKGBUILD `install=NAME.install`.
Pacman runs the native hooks.

Index native archives with either `.pkg.tar.zst` or `.pkg.tar.xz`.
`arch-clean-install.sh` uses the same publisher before the package install.
This checks the index, not the production signatures.


`provides` alone does not let pacman remove another package. The `backup` field
in a new archive does not change the old archive. Test the real transaction
with administrator edits, deletion and combined effective `NoUpgrade` and
`NoExtract` policy. A PKGBUILD is not transaction evidence.

When an upstream archive has no git submodules, use `sources` instead of an unpinned clone in a build step. Each extra archive has an HTTPS URL, SHA-256, filename, path below the source tree, and optional `strip_components`. Tideforge emits those archives as native RPM or Pacman sources and unpacks them before the build. This keeps complex source sets reviewable and repeatable. No recipe can pass promotion until CI builds its full source set.

A `custom` recipe can add a step for one target only. Tideforge unpacks an extra source with `targets: [<target>]` only for that target. `build.targets.<target>.commands` run before `build.commands`, and `install.targets.<target>.commands` run after `install.commands`, in the same shell. Tideforge rejects targets the recipe omits. Use this only when one target lacks a dependency. Example: `tuna-desktop` builds a private `gtk4-layer-shell` on `trixie`, because trixie's version is too old.

A custom recipe's deb build owns its whole lifecycle. `debian/rules` runs `dh $@ --buildsystem=none`, so `debhelper` never configures or tests upstream's build system beside recipe scripts. A custom recipe with multiple `outputs.deb.packages` installs into `debian/tmp` (passed as an absolute path like `%{buildroot}`), and each package's `files` become its `.install` list. Example: `gtk4-layer-shell` on `noble` splits into `libgtk4-layer-shell0` and `libgtk4-layer-shell-dev`.

`noble` is Ubuntu 24.04 (`gurnard`'s base), published at `https://repo.tunaos.org/tideforge/ubuntu-noble/` (`publish-tideforge-debs.yml` label `ubuntu-noble`). Noble's default Rust is 1.75, so its `rust` capability uses Ubuntu's `rustc-1.97`/`cargo-1.97`; recipes put `/usr/lib/rust-1.97/bin` first on `PATH`. Noble never shipped `gtk4-layer-shell`, so `packages/gtk4-layer-shell` builds it there as a system library.

The `gentoo` target (format `gpkg`, [ADR 0002](adr/0002-gentoo-overlay-and-gpkg-binhost.md)) turns a recipe into an ebuild in a one-package overlay named `tunaos`. The recipe must set `build_system: custom` and `outputs.gpkg.category` (like `gui-wm`). A recipe that needs `rust` inherits `cargo.eclass`; `build.rust_version` sets `RUST_MIN_VER`. The cell runs `emerge` in the target's `stage3` into a `gpkg`, and verify installs that `gpkg` into a fresh `stage3` with no overlay. `publish-tideforge-gentoo.yml` signs `gpkg` files into `https://repo.tunaos.org/gentoo/binpkgs/<arch>/` and serves the overlay at `https://repo.tunaos.org/gentoo/overlay/tunaos-overlay.zip`.

Cargo recipes build with `--locked` by default. An upstream release with a stale *root-package* entry in `Cargo.lock` may set `build.cargo_locked: false`. It must also set `build.cargo_lock_reason`. Maintainers accept it only after a review of the lockfile diff in the target build.

### GNOME 51 redirected smartcards: native SSSD

Arch revision `49a6c3408d0431606b99d1ddb035ce2e40c071ea`
is the base for `sssd`.
It retains the paths from `configure`, the `sssd` user and `!lto`.
It keeps sysusers, tmpfiles and the logrotate backup.
The hooks restore the groups and capabilities.

The Kerberos plugins link `libverto`. Declare it as a runtime dependency.

Version 2.13.1 adds two changes from SSSD:

- [f2696b80](https://github.com/SSSD/sssd/commit/f2696b80a153d8ad61f66e4611efd2dff3c6410c)
  forwards allowlisted, validated `GDM_AUTH_SESSION_ID` through the PAM
  request and into `p11_child`/`krb5_child`. The responder can then select
  the card from the correct GRD session.
- [b1f2ffc7](https://github.com/SSSD/sssd/commit/b1f2ffc7d3f74d5fd1c0091d98c19f5401b4013b)
  grants only the dedicated SSSD user the upstream
  `org.gnome.remotedesktop.use-grd-pcscd` action.

Version 2.13.1 keeps `state->sss_certmap_ctx` as unchanged context.
See [the backport](../packages/sssd/f2696b80-grd-session-2.13.1.patch).
See [the comparison](../packages/sssd/f2696b80-backport-provenance.json) for the hashes.
Apply both patches with `--fuzz=0`.

The build uses the source archive and two patches with fixed hashes.
This does not prove a published package or a login with a card through GDM.
Normal factory CI must build and install the package.
GRD51/GDM51 consumers must test actual redirection.

The package does not enroll a domain or change PAM or OpenSC configuration.
It does not enable smartcards or start a listener. Administrators must opt in.
Tests for password/NTLM transport, Kerberos PKINIT and PAM with cards are distinct.
### Maintained native Arch split packages

Use `outputs.arch.native_pkgbuild` to retain an owned PKGBUILD.
Tideforge does not generate a model of split packages.
The native contract is not a pacman metadata array.
With this contract, the owned PKGBUILD supplies all arrays, including `backup`.
Its `path` and `sha256` pin `packages/<name>/PKGBUILD`.
The `files` list pins up to sixteen patches in that recipe's `patches/` directory.

Each input must be a regular UTF-8 file inside the recipe.
Each file can contain at most 1 MiB.
The renderer preserves all bytes and line breaks.
The action key covers the recipe directory and the renderer.
It also covers the shared code for admission.

`packages` lists every required output.
`optional_packages` lists other outputs that makepkg can generate.
The verifier rejects missing, duplicate or unknown outputs.
It rejects mismatched versions or architectures and checks exact dependencies.
Optional symbols cannot replace a required package.

`packages/gdm/` builds GDM and libgdm **51.1.1-1.1**.
Its base is [Arch revision 36e76b2b](https://gitlab.archlinux.org/archlinux/packaging/packages/gdm/-/commit/36e76b2b4674dc196e611782c4f8f6d5e476e231).
It keeps the PAM configuration and declarations for conffiles.
It keeps the Meson checks, Xsession patch and split ownership.
`prepare()` applies both patches to the release archive.
Both archive and patches have fixed hashes.

GDM needs the exact libgdm version from the same build.
`gdm-debug` can accompany that pair.
It cannot replace either package.
The recipe admits x86_64 only.
We do not claim ARM or CPU qualification.

The patch sends `SetSessionName(get_session_name(self))` before `Open` starts to save account details.
It does not change program sessions.
It does not change the resolver for explicit, saved or fallback choices.

In [run 41245509890](https://github.com/tuna-os/tuna-desktop/actions/runs/41245509890),
two observers saw no calls to set the session for User1001.
Worker markers: unavailable; debug off.
Their absence proves nothing about the save stage.
This evidence supports the candidate.
It does not prove the cause or runtime behavior.

We applied both patches to the verified archive.
Only `data/Xsession.in` and `daemon/gdm-session.c` changed.
We ran a C smoke with the patched function and original resolver.
Explicit, saved and fallback names reached the setter before `Open`.
Program sessions skipped the setter.
A missing conversation emitted no calls.

The smoke used stubs for the worker and default lookup.
Those stubs do not test real GDM, PAM, D-Bus or AccountsService.
We deleted the temporary source and binary.
Tests check admission, bounds for rendered files, and metadata for both packages.
The C smoke is not a permanent test.

The factory built both unsigned packages on x86_64.
It also built `gdm-debug`.
Meson: one pass, zero failures.
The validator accepted the pair.
The verifier installed both packages from the staged repository.
It checked their ELF closure, versions and owners.

Both containers reported 8 GiB memory.
Both reported zero swap and CPU quota 200%.
We removed both containers.

The build warned about backup paths that the package did not contain.
We kept these warnings.
We did not change upstream PAM configuration or declarations for conffiles.
These checks do not prove login or creation of a physical record for AccountsService.

This change does not enable signed publication.
It does not change image pins.
Runtime checks must pass before promotion.
The consumer must select both packages after its last `pacman -Syu`.
It must check both versions.
Both journeys must pass before we call the issue fixed.

Source checks and the C smoke do not prove those journeys.
The package build and staged installation do not prove them.

### Queue-only pull requests and native canaries

A target queue can serve several native release families. With
`--canary-common`, a queue-only change tests the first declared tier of every
selected native cell. Keep all family and architecture combinations. Do not
collapse them to one representative. Run 39466490732 selected twelve chains for GNOME with no depth limit. The queue
branch returned before this bound took effect.

A change to a cell's own manifest or source still builds the full chain.
For example, a GNOME queue change plus a GNOME 51 manifest change selects six
full GNOME 51 cells and six GNOME 50 canaries. Dependency-graph edits and runs
without `--canary-common` retain full builds. This does not establish a policy
that every pull request must avoid full builds. The tests in
`tests/test_target_queue_canary_bounds.py` cover these distinctions.

### One isolated manual attempt

The `single_attempt` boolean is optional and defaults to false. Use it only
with a manual dispatch, one exact full-chain `cell`, and `source_revision`
set to the full commit SHA. The planner rejects a different run SHA,
selectors, shared-change modes, and batch offsets. Leave the other dispatch
fields empty. Normal PR, push, and scheduled runs keep their existing rules.

This mode runs one native job with a 360-minute limit and a 4.5-hour soft
build budget. It adds no continuation jobs. The plan and artifact jobs also
use runner time. A partial result remains partial: the final step fails if
the chain deferred, after the workflow retains the available artifacts.
Failure logs and partial packages remain available for diagnosis.

Complete,
validated outputs can enter the Actions cache. Deferred outputs cannot.

A manual run does not promote to the authoritative R2 cache, the shared ORAS
store, live repositories, or family OCI tags. EL10 artifacts from this run
have checksums and SBOM metadata, but no production RPM signatures or
main-push attestations. A successful job proves its existing build and smoke
checks; dependency closure for the full desktop and boot qualification remain separate.
