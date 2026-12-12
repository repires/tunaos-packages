# Tideforge switch-over readiness

Assessed 2026-07-27 against `feat/universal-package-recipes` (#115) with the fixes
from #125 applied.

`README.md` sets the bar: Tideforge must prove source, build, install, and runtime parity before it replaces native GNOME packages on EL10. `docs/PACKAGE_FACTORY.md` sets a stricter rule. Every candidate must build in its target root, pass tests, install from a staged repo, and pass a smoke test if it affects a session.

> **Addendum, 2026-09-02.** `docs/PACKAGE_FACTORY.md` ("One contract, one build engine per target") settles the open strategy question. Tideforge stays the renderer for targets with full coverage (COSMIC and Niri on EL10 and deb; Niri/DMS on Tumbleweed and Arch). Each engine builds in its own root, and they share the contract (roots, gates, status board, and promotion rule). We tested and rejected a BuildStream-style "build once, package at the end" flow for compiled software (`experiments/tideforge-universal-intermediate.md`).

> We consume GNOME on Hummingbird from `utah-packages` instead of a local build (`HUMMINGBIRD-TARGET.md` §7-8). GNOME on DEB uses its own chain (`gnome51-deb.yaml`), not Tideforge. The runtime-gate table below remains open work.

## Verdict

**We cannot "move all TunaOS packages to Tideforge".** And that is not because Tideforge is immature. That queue uses `implementation: native-spec` for EL10 GNOME, so there is nothing to switch.

Only two stacks — **COSMIC and niri** — have recipes for every root today. Even those cannot pass promotion under the current contract, because the runtime gates that the contract needs do not exist yet.

| Parity dimension | State | Evidence |
| --- | --- | --- |
| Source | **Proven** | `verify-tideforge-source.py` runs per package in CI; every recipe pins URL + SHA-256 |
| Build | **Proven** (after #125) | All 40 recipes render for every declared target, 0 failures |
| Install | **Partial** | 8 `Clean-install` jobs out of 40 recipes |
| Runtime | **Not started** | 0 of 12 declared gate types implemented |

## Recipe coverage per queue root

40 recipes exist. Coverage of the roots each queue declares:

| Queue | Target | Implementation | Roots | Have recipe | Missing |
| --- | --- | --- | ---: | ---: | --- |
| cosmic | el10 | native-spec | 14 | **14** | — |
| cosmic | ubuntu | tideforge-debian | 14 | **14** | — |
| cosmic | debian | tideforge-debian | 14 | **14** | — |
| gnome | el10 | native-spec | *(build_order)* | — | *Tideforge not proposed* |
| gnome | ubuntu | tideforge-debian | 9 | **1** | glib2, gobject-introspection, gtk4, libadwaita, mutter, gnome-shell, gnome-session, gdm |
| gnome | debian | tideforge-debian | 9 | **1** | *(same 8)* |
| kde | el10 | native-spec | 3 | **3** | — |
| kde | arch | tideforge-pkgbuild | 4 | **4** | — |
| niri | el10 | native-spec | 9 | **9** | — |
| niri | ubuntu | tideforge-debian | 8 | **8** | — |
| niri | debian | tideforge-debian | 8 | **8** | — |
| niri | opensuse-tumbleweed | tideforge-rpm | 8 | **8** | — |
| niri | arch | tideforge-pkgbuild | 9 | **9** | — |
| xfce | el10 | native-spec | 4 | 3 | xfce4-wayland |
| xfce | fedora | native-spec | 3 | 2 | libxfce4ui |
| xfce | debian | tideforge-debian | 3 | 2 | libxfce4ui |
| xfce | arch | native-pkgbuild | 3 | 2 | libxfce4ui |

**Read the DEB row for GNOME twice.** Both GNOME DEB queues select Tideforge and declare 9 roots, but only `bazaar` has a recipe. The eight missing recipes cover the full GNOME platform (`glib2` through `gdm`). That is not a small gap; it is the main body of work, untouched.

## Declared gates vs. implemented gates

Counted across all five queue manifests:

| Gate | Times declared | Implemented? |
| --- | ---: | --- |
| container-build | 12 | **yes** |
| rpm-md-stage-install | 7 | partial — 8 `Clean-install` jobs total |
| apt-stage-install | 7 | partial — same |
| greetd-login | 7 | **no** |
| mock-build | 5 | **yes** |
| niri-session-smoke | 5 | **no** |
| xfce-wayland-session-smoke | 4 | **no** |
| cosmic-session-smoke | 3 | **no** |
| gnome-session-smoke | 3 | **no** |
| pacman-stage-install | 3 | partial |
| plasma-session-smoke | 2 | **no** |
| selinux-enforcing | 1 | **no** |

**Every runtime/session gate exists on paper, and CI runs none of them.** The manifests define a promotion contract that CI cannot check now. Until CI runs those gates, no Tideforge recipe qualifies for promotion, even with a green build matrix.

In contrast, the native EL10 path for GNOME *does* run a runtime check. `build-gnome50-verify.yml` boots a CentOS Stream 10 VM under Lima and waits for GDM. It checks that `gnome-shell` runs without a crash loop and scans the journal for crashes. Tideforge must meet that same bar, and that workflow serves as a clear template. (#430 later retired that workflow; read it from history with `git show ea532698^:.github/workflows/build-gnome50-verify.yml`.)

## COSMIC installs and smokes, but the full staged closure is still ahead

`cosmic-session`'s gate cell (unified factory, #430) installs the package in a clean container and checks its smoke contract. `start-cosmic` and the `wayland-sessions` desktop file exist, yet we still cannot stage the full desktop. The rest of the runtime closure (`greetd-selinux`, `adw-gtk3-theme`, and nine sibling COSMIC packages) lacks factory builds.

So COSMIC passes its per-package install and smoke gate, not the full desktop gates (`rpm-md-stage-install`, `greetd-login`, or `cosmic-session-smoke`) that the edition needs.

## Other gaps found

* **Manifests declare `aarch64`, but CI never builds it.** `manifests/package-factory.yaml` lists `[x86_64, aarch64]` for `el10` and `amd64, arm64` for `ubuntu`/`debian`. Tideforge CI builds only `x86_64`/`amd64`, so promotion would ship half an architecture set.
* **niri on Arch fails to build.** `ld.lld: undefined symbol: spa_format_parse_libspa_rs` and six errors like it come from `pipewire-rs`/`libspa` skew against Arch `pipewire`. This is an upstream build failure, not a recipe or renderer bug, and it remains open.
* **CI ignored `build_repositories`.** The manifest lists `build_repositories: [crb, epel]` for `el10`, but `rpm-payload` enabled only CRB. That caused 13 of the 18 failures fixed in #125. We need a check that verifies each workflow's buildroot against its contract.

## Recommended sequence

1. **Do not** try to move GNOME/EL10 to Tideforge. It uses native specs by design, and `README.md` keeps it authoritative. Treat this as settled.
2. **Build the session gates first**, using `build-gnome50-verify.yml`'s Lima+VNC pattern. Start with `greetd-login`: it appears in 7 manifests and gates both COSMIC and niri.
3. **Promote niri next**, not COSMIC. `niri` has full recipe coverage across four targets and the smallest runtime closure. COSMIC waits on runtime siblings that lack factory builds.
4. **Add `aarch64`** to the Tideforge matrix before promotion, or narrow the manifest's target list to match CI.
5. **Treat GNOME-on-DEB as its own project**, not a Tideforge rollout step. Eight core packages (`glib2`, `gtk4`, `mutter`, `gnome-shell`, `gdm`, and siblings) match the scope of native EL10 work.

## What #125 does and does not prove

#125 fixes all 18 `Build Tideforge supported targets` failures. That proves the **build** step across those recipes and clears noise from the readiness view. It does **not** advance source, install, or runtime readiness, because CI lacks those gates. Read a green matrix on #115 as "the renderer works", not "Tideforge can replace native builds."
