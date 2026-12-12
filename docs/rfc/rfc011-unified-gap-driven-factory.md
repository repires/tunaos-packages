# RFC 011: One gap-driven factory

**Status:** Accepted (hanthor, 2026-08-18).
**Amended:** 2026-08-19 (#430). Design §3 and Phase 2 now match `package-factory.yml` and `package-factory-cell.yml` instead of per-format workflows.

**ADR:** [0001](../adr/0001-rfc011-unified-gap-driven-factory.md).
**Issue:** [#418](https://github.com/tuna-os/tunaos-packages/issues/418).
**Owner:** hanthor.
**Related:** `docs/PACKAGE_FACTORY.md` (promotion contract), `docs/TIDEFORGE-READINESS.md` (switch-over verdict), `manifests/package-factory.yaml` (target contract), tunaOS `PACKAGE-SOURCING.md` (source tiers), tunaOS `.github/green-criteria.yml` `upstream_references` (image parity).

## Problem

TunaOS ships one desktop experience across many bases. The factory that feeds those images did not grow that way. It grew around each crisis that created a piece:

| Factory family | Workflows | Origin |
| --- | --- | --- |
| EL10 GNOME backport | `build-gnome49/50/51-{distributed,package,verify}` (9) | EL10 ships GNOME 47-era |
| XFCE / XFWL4 | `build-xfce-{distributed,package,fedora,arch-validation}` (4) | Wayland XFCE exists nowhere upstream |
| Hummingbird | `build-hummingbird-{distributed,desktops}` + `hummingbird-gap-drift` (3) | A distro whose repos are incomplete |
| Tideforge | `build-tideforge-{supported,arch}`, `publish-tideforge-debs`, `seed-tideforge-source-cache` (4) | The intended generalization |
| One-offs | `build-fprintd-aarch64` etc. | Individual gaps |

Each family keeps its own build order (`build-order*.yml`, curated by hand), repo generation, publish gate, skip logic, and drift checks. This has three real costs:

1. **Copy-paste drift.** The `createrepo_c --update` bug (#358) has a fix in `build-xfce-package.yml`. It stays unfixed in `build-xfce-distributed.yml`, `build.yml`, and all three GNOME workflows. One bug, five copies, one fix.
2. **Hand-curated build orders rot.** Hummingbird listed 1248 sources until a check against the live upstream index showed 673. Other families maintain orders by hand and memory; nothing checks when target repos change. When EL10.1 or Fedora 45 ships a package we build, nothing tells us to *stop*.
3. **Checks at plan time skip the source policy.** In `PACKAGE-SOURCING.md`, tunaOS uses system repos first and Tideforge second. A build need is a query against the target's repos, yet only Hummingbird runs that query.

Meanwhile, multiple targets need the same stacks: EL10 needs GNOME, Wayland XFCE, *and* COSMIC (now a COPR — the top audit issue). Ubuntu lacks COSMIC and `quickshell`; DMS has no DEB runtime closure. Today each `(stack × target)` pair is a separate manual build.

## What already exists and points the way

This RFC needs little new invention. The pieces exist; we have not joined them yet:

- **The gap engine.** `scripts/measure-hummingbird-gap.py` reads `manifests/hummingbird-desktops.yaml`, resolves dependencies against a **live repo index**, applies `runtime` or `selfhost`, and emits tiers. A drift workflow runs only when repo metadata changes and opens a PR. This mechanism is general, though wired to one target now.
- **The catalog shape.** `manifests/hummingbird-desktops.yaml` keeps intent separate from execution.
- **The target contract.** `manifests/package-factory.yaml` lists targets, formats, and R2 paths. `manifests/package-builds.yaml` holds legacy native queues as data (#430) so they build without workflows.
- **The recipe layer.** Tideforge recipes cover 40 packages with source and build parity (`docs/TIDEFORGE-READINESS.md`). Native specs on EL10 support complex bootstraps for GNOME (scriptlets, triggers, SELinux, bootstrap variants) that recipes cannot model.
- **The image-side consumer.** tunaOS runs per-cell parity checks against Bluefin/Aurora daily (`green-criteria.yml` `upstream_references`). This RFC builds the factory half of that loop.

## Options considered

**A. Status quo, plus discipline.** Keep the families; fix bugs in all copies. Rejected: #358 proves discipline fails when no shared structure holds copies together.

**B. Rewrite everything into Tideforge recipes.** Rejected by evidence: `docs/TIDEFORGE-READINESS.md` states the EL10 GNOME queue uses `implementation: native-spec`, with "nothing to switch". Forced scriptlets, SELinux, and bootstrap logic would break a simple recipe format.

**C. One catalog + per-target gap checks + one orchestrator; payloads stay diverse.** Chosen. The catalog owns *identity* (what, version, patches, targets). The gap engine owns *whether and in what order* each target builds. The orchestrator owns *how builds run*.

The payload (recipe or spec) owns *how the package builds*. Nothing that works changes.

## Design

### 1. The catalog (`manifests/catalog.yaml`)

One entry per factory package:

```yaml
packages:
  - name: xfconf
    upstream:
      source: https://…/xfconf-4.20.0.tar.bz2
      sha256: "…"
      version: 4.20.0
    patches: [patches/xfconf/*.patch]        # shared across all targets
    packaging:
      rpm: { tideforge: packages/xfconf }    # or: native: src/xfce-wayland/xfconf
      deb: { tideforge: packages/xfconf }
    targets: [el10, fc44, hummingbird, noble]  # where a gap may exist
    membership: runtime                        # runtime | selfhost, as today
```

Rules, checked by tests:

- Every package in a workflow matrix or `build-order*.yml` appears in the catalog, and the reverse. (This prevents "under `packages/` with no matrix" traps from `PACKAGE_FACTORY.md`.)
- `targets` may name only targets from `manifests/package-factory.yaml`.
- A package without a `packaging` entry for a target's format cannot list that target.

### 2. The gap engine (`scripts/measure-target-gap.py`)

Generalization of the hummingbird measurer, target-parameterized:

```
measure-target-gap.py --catalog manifests/catalog.yaml --target el10
  → build-order-el10.yml        (tiered, only packages the target's live
                                  repos cannot supply at the required version)
```

- **System-repos-first becomes computed, not remembered.** If the target index meets the rule, the package drops out of that target's order. When a distro catches up, a review PR removes it.
- **One drift workflow per target.** Like Hummingbird, each checks live `repomd` or `Packages` revisions on change and opens a PR with diffs.
- **Curated orders become generated outputs with a proof check**. Phase 1 ends once regeneration matches the curated order, or the PR explains diffs.

### 3. The orchestrator — one unified format-agnostic factory *(amended 2026-08-19)*

The first design had one reusable workflow per format (`build-rpm-distributed.yml`, `build-deb.yml`, `build-arch.yml`). #430 made a *more* unified shape, which this RFC adopts:

- `package-factory.yml` is the single planner and gate. It computes affected cells `(package | native queue, target, architecture, release track, engine)` and runs only those.
- `package-factory-cell.yml` is the single build boundary. Each cell gets a content-addressed key, restores exact output from cache, verifies every byte, and skips compile after checks pass.
- `manifests/package-factory.yaml` holds the target contract (formats, R2 paths). `manifests/package-builds.yaml` holds legacy native queues as data so they build without workflows.

We removed the per-family workflows (`build-gnome*`, `build-xfce*`, `build-hummingbird*`, `build-tideforge-*`, `build-fprintd-*`). Shared logic — tiers, already-built skips (#410), `createrepo_c --update` fixes (#358), staged installs, publish gates, and R2 paths — now lives once in the factory.

### 4. What does NOT change

- **Native EL10 specs stay authoritative** for the GNOME bootstrap, per the `TIDEFORGE-READINESS` verdict. The catalog references them; not one spec changes.
- **No automated promotion to R2** returns here. The post-incident rule (`INCIDENT-repo-wipe-gnome.md`) stands. Promotion needs runtime gates first (Phase 3 prepares it; a later RFC enables it).
- **The source tiers** (tunaOS `PACKAGE-SOURCING.md`) stay intact. This RFC enforces them; it does not change them.
- **No cross-format binary reuse.** A `.deb` is not an `.rpm`. Shared wins are source pins, patches, versions, workflows, and gates — never binaries.

## Plan of attack

Each phase lands on its own, adds value alone, and is a safe stop point. No phase rewrites a live build.

**Phase 0 — catalog, no behavior change.**
Write `manifests/catalog.yaml` for every package any family builds today. Add completeness tests (`matrix ⊆ catalog ⊆ matrix`). CI stays untouched: the catalog starts passive.
*Gate: completeness test passes; every package records source, version, and build ref.*

**Phase 1 — gap engine, shadow mode.**
Generalize the measurer and add per-target drift workflows. For each family, rebuild its order from the catalog and diff against the curated file until differences match or have explanations. Convert Hummingbird first (it works this way now), then `build-order-xfce-fedora.yml`, `build-order-xfce.yml`, GNOME 49/50/51, and `build-order.yml` last.
*Gate per family: the generated order matches the curated one, or the PR explains diffs. Delete the curated file and commit the generated one with its provenance header.*

**Phase 2 — orchestrator consolidation.** ✅ **Landed via #430 (2026-08-19), which replaced per-format workflows with one unified factory**. We removed the copied families in one merge and replaced them with `package-factory.yml` + `package-factory-cell.yml`, driven by `package-factory.yaml` + `package-builds.yaml`, with content-addressed reuse and SLSA attestation. Required contexts stayed as zero-build aliases during the ruleset transition.
*Gate satisfied: the merge queue ran the `package-factory` matrix green.*

**Phase 3 — runtime gates, then (separately) promotion.**
Make the 12 declared gate types from `docs/TIDEFORGE-READINESS.md` work on the unified orchestrator — once for all families. COSMIC and DMS closures (now "payload-only, no install check" — #169) add staged-install checks once complete.
*Gate: the `PACKAGE_FACTORY.md` "not covered" table shrinks steadily; each removal cites its run. Auto-promotion stays out of scope and needs its own RFC with incident safeguards.*

**Cleanup.** ✅ Done in #430. The factory has one catalog, one gap engine + N drift checks, and one format-agnostic factory (`package-factory.yml` + `package-factory-cell.yml`) over diverse payloads. Workflow count dropped from ~20 to ~2 factory workflows and auxiliary jobs (`lint.yml`, `validate-package-factory.yml`, legacy `build.yml`/`build-distributed.yml`, `publish-tideforge-debs.yml`, `r2-inventory.yml`, and non-factory cron jobs).

### Post-#487 workflow census (2026-08-31)

The other auxiliary workflows are intentional, yet have different roles. This table lists the dormant-workflow audit from [#487](https://github.com/tuna-os/tunaos-packages/issues/487):

| Workflow | Verdict | Boundary / follow-up |
|---|---|---|
| `build.yml` | **Break-glass, expiry 2026-12-31** | Retained only for manually recovering a pre-factory RPM build; normal work must use `package-factory.yml`. Revisit at the RFC 011 Q4 review. |
| `build-distributed.yml` | **Break-glass, expiry 2026-12-31** | Retained because `scripts/generate-distributed-workflow.py` still generates and audits its topology; it is not a supported publishing path. Delete after the generator and its historical consumers are retired. |
| `validate-hummingbird-desktops.yml` | **Retained validation** | The hummingbird catalog is still a separate measured input to the factory. Its PR/push check is a validation boundary, not a second build path. |
| `seed-tideforge-source-cache.yml` | **Retained auxiliary** | Seeds the content-addressed source cache consumed by factory cells; it does not build or publish packages. |
| `bump-stable-package-sources.yml` | **Retained auxiliary** | Updates source pins, not build output. A future catalog-driven source-update pass may replace its per-stack jobs. |
| `upstream-drift.yml` | **Folded/parameterized** | One matrix workflow reads `gap_measurement.drift` blocks from `manifests/package-factory.yaml`; adding a target requires data, not a copied workflow. |

This is a partial cleanup on purpose: if we delete both break-glass files before we remove their generator boundary, our topology tools break. The expiry makes that debt visible so the legacy path cannot stay an unbounded second factory.

## Risks

- **The catalog turns into a second truth that drifts.** Phase 0 tests fail CI on drift. Phase 1 derives build orders from the catalog so it stays central.
- **Regeneration never matches a curated order byte for byte.** Acceptable: the gate is exact-or-explained. A PR diff we can defend (a package the target now ships, a stale pin) proves the mechanism works.
- **The reusable workflow can block family quirks.** Quirks stay in mock configs and payloads per family. The orchestrator holds only shared steps. If a quirk resists, that family converts last — partial rollout still clears four copies of each bug.

## Success criteria

1. #358's class of drift cannot recur (one repo-generation path).
2. A distro update that covers a factory package opens a PR that *removes* work.
3. Adding a package for a target needs a catalog entry + payload, not a workflow.
4. The `PACKAGE_FACTORY.md` exceptions table shrinks and cannot grow silently (completeness tests).
