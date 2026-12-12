# RFC 012: From the ask to a working stack

**Status:** Proposed.
**Owner:** unassigned.
**Related:** RFC 011 (`docs/rfc/rfc011-unified-gap-driven-factory.md`, the gap engine), `docs/PACKAGE_FACTORY.md` (promotion contract), `manifests/package-factory.yaml` (target contract), `.github/workflows/build-chain-fanout.yml` (the wave), tunaOS `.github/green-criteria.yml` (**what "ready" means**), tunaOS `build_scripts/checks/verify-desktop-experience.sh`, tunaOS `.github/workflows/reusable-build-image.yml` (the boot Gate).

## The deliverable is a stack, not a repository

Anyone who asks for `"gnome 51 on hummingbird"` wants an image that boots into a usable session. In `.github/green-criteria.yml`, tunaOS defines that bar per `(variant, flavor)` cell:

| criterion | proves | enforcement |
| --- | --- | --- |
| `builds` | the image builds and reaches its published tag | blocking |
| `desktop` | the declared desktop is present and startable | blocking |
| `boots` | a QEMU boot emits `TUNAOS_DESKTOP_CONTRACT_OK` on ttyS0 | blocking |
| `no_silent_omissions` | nothing was dropped without being surfaced | blocking |

**Every stage of the chain exists.** The packages repo builds the tree and publishes to `repo.tunaos.org`. On tunaOS, `build_scripts/10-base-packages.sh` points the hummingbird image at that prefix. Then `build-hummingbird.yml -f flavor=gnome` builds the image, and the contract sweep and Gate check it. Nothing joins those steps, and **the packages side does not know what the image side needs**.

## Problem

Today, a human runs a manual loop to stand up a desktop on a target. The GNOME 51 / hummingbird night of 2026-08-28 shows the pattern. Every step was mechanical except three:

| What happened | How long | Was a decision needed? |
| --- | --- | --- |
| Dispatch a fan-out wave | seconds | no |
| Wait for it | 3–4 h | no |
| Read the served count off the live index by hand | minutes | no |
| Read eight failed packages, establish that seven were one cascade | ~20 min | no |
| Decide gtk4's pango wall needed a spec bump | minutes | **yes** |
| Cancel a superseded wave, dispatch the next | minutes | no |
| Repeat, four times | all night | — |

2 waves cancelled mid-run, and neither published anything. The publish job needs `band4-x86` and `band4-arm`, so a wave that fails at band 1 loses three hours of work. The third wave started from the same 580 served packages as the first.

There are three separate problems, and only one concerns the build itself:

0. **The goal was the repo, not the stack.** On 2026-08-28, the hummingbird index stood at `580/673` on the build order. Yet it had only **3/10** of the packages a GNOME session needs. A loop that raises the first count spends waves on `vdirsyncer` and `hplip` while `gdm`, `gnome-shell`, `gnome-session`, and `nautilus` stay absent. Each wave raises `580/673` without progress on the stack.

   This is real, not theory. tunaOS's contract check records the outcome:

   > Measured on tunaOS run 32813037866 (2026-08-25): the image held 410 packages — `gnome-backgrounds` and `gnome-user-docs`, no `gnome-shell`, no `gdm`, no `mutter`, no `gtk4` — and this check marked it passed. The boot gate failed 15 minutes later on a marker it could never emit, because upstream had dropped those packages (`tunaos-packages#519`).

   `IS_HUMMINGBIRD` waives every check there so hummingbird can bootstrap against incomplete repos. That is a human policy choice. As a result, the image build *cannot* warn you when the repo is not ready. It builds an empty desktop, and the Gate catches it 15 minutes later. **This side can answer it in seconds, before CI dispatches anything.**

1. **There is no way to name the ask**. The gap engine reads the target index, computes the root closure against a reference, and subtracts target packages. Then it orders tiers by `BuildRequires`. We generate that build tree, not curate it. Yet `"gnome 51 on hummingbird"` is not a command you can run: six files must agree before the engine builds it. A missed file fails with no error (an omitted `source_paths` entry keeps the old cache key). Meanwhile, `el10` defines no `gap_measurement`, so `build-order-gnome51.yml` and `build-order.yml` stay hand-edited.

2. **Nothing keeps at it.** One wave is not convergence. Every piece for convergence exists: served-NVR skips, partial resumes, budget deferrals, and `!cancelled()` artifact collection. Still, no controller measures, dispatches, re-measures, and separates "in progress" from "stuck".

3. **Every try starts cold.** `MOCK_CACHE_DIR` points to `runner.temp`, and each job builds a local repo from scratch. Only the final publish keeps output. Fix of one spec costs a whole wave. In addition, repeated setups of the minimal buildroot take 34.1% of mock time (`docs/hummingbird-throughput.md`, Result 2).

## Design

Three pieces, each useful on its own.

### 1. The request is the front door

`scripts/build_request.py` resolves `"gnome 51 on hummingbird"` from the target contract, its roots manifest, and `package-builds.yaml`. Everything it outputs comes from those files, so a new target needs a contract block instead of code (`scripts/factory_contract.py` checks that rule). `scripts/request.py` provides the CLI (`just want "gnome 51 on hummingbird"`). With `--measure`, it reads the live index and reports: **580 of 673 served, 93 to go.**

A release absent from the roots manifest is not a typo; it is a **move**, and the tool flags it. Six files name `src/gnome-51` across three groups, and that split matters:

| Category | Files | What `--adopt` does |
| --- | --- | --- |
| Mechanical | roots manifest, `package-builds.yaml`, `catalog.yaml`, the fan-out's epoch derivation | moves all of them, or none |
| Decided | `manifests/dependency-trees/gnome.yaml` — a `stable:`/`next:` table where a real move shifts both rows | reports it, never rewrites it |
| Historical | comments recording #542's downgrade and the guards against it | never touched |

`tests/test_a_release_move_touches_every_declaration.py` checks that no tracked file with a live track falls outside those three groups. The table cannot go stale silently, which prevents partial moves.

### 2. The objective is the stack, in ordered stages

`scripts/stack_readiness.py` splits wanted names into three ordered stages. **Only the first open stage decides next steps:**

| stage | what it is | why it comes first |
| --- | --- | --- |
| `contract` | the desktop's `required_packages` | tunaOS's `desktop` criterion hard-fails without these, and the Gate cannot emit its marker |
| `session` | `install_packages` minus the contract | the portals, keyring, gvfs backends and session units that make a session *usable* rather than merely startable |
| `order` | everything else the build order carries | the tail |

Live, 2026-08-28:

```
contract     3/10    remaining 7   gdm, gnome-control-center, gnome-initial-setup,
                                   gnome-session, gnome-shell, nautilus,
                                   xdg-desktop-portal-gnome
session     30/48    remaining 18
order      562/638   remaining 76
```

A stage with scores and no *order* would let the tail pass as progress. When we judge on the open stage, `"580/673 and up"` no longer reads as success while `gdm` stays absent.

**The limit of a name.** We measure readiness by name, and a name is not enough on its own. The index serves `gtk4` at 4.22.1 while `gnome-shell` needs `>= 4.23`, so `gtk4` counts as present yet nothing links against it. That is the `pango` 1.57/1.58 wall, and other tools share it. The contract check in tunaOS inspects names on purpose, and the gap engine resolves by name too. `scripts/simulate-buildroot-resolution.py` already checks versioned and boolean deps against real buildroot repos. Next, we wire its result in as a fourth stage; until then, a closed contract stage does not prove a buildable one.

### 3. The loop stops itself

`.github/workflows/converge.yml` runs measure → wave → measure → wave → measure → wave → report. Each wave uses the same fan-out as a manual dispatch (`build-chain-fanout.yml` added `workflow_call` with identical inputs, verified by test). Between waves, `scripts/plan-converge.py` checks the **published index** and picks a verdict:

```
every stage closed         packages-ready
the open stage advanced    continue   the wave moved the STACK
the open stage stood still blocked    rebuilding cannot fix this
waves spent                budget     report the residue
```

It checks the index, not the wave's status, because a green shard only shows its packages built. That does not prove anyone can install them, which is how #519 failed.

We deliberately do **not** call the terminal verdict `done`. Nothing here proves a desktop boots; only tunaOS's Gate proves that. This side proves the negative that wasted whole runs: while the contract stage stays open, an image build *cannot* boot into a session.

`blocked` is the core idea. The loop hits the limit of what rebuilds can fix and hands off instead of waste on runners.

### 4. The handoff is one blocker per root cause

`scripts/classify-chain-failures.py` turns the residue into blockers. Its main job is the cascade split, shown by the 2026-08-28 wave: eight red packages, **one blocker and seven dependents**. `gtk4` could not build against `pango` 1.57. `libadwaita`, `mutter`, `gnome-shell`, `nautilus`, `xdg-desktop-portal-gnome`, `gnome-control-center`, and `gnome-initial-setup` build against `gtk4` or `mutter-devel` and never had a chance. That took a person twenty minutes to trace; now a script reads it from the logs.

We sort roots into classes this factory knows: `upstream-fetch`, `chain-infra`, `spec-changelog`, `unconditional-test-buildrequires`, `version-blocked`, `unsatisfied-buildrequires`, `patch-rejected`, `compile-error`, and `no-output`. `unclassified` and `not-reached` are first-class outcomes too. A classifier that always guesses would blame lines near the end, a mistake this repo already made once.

The residue list comes from measurement, not `Failed packages` in a job log. A failure whose line scrolled off a truncated tail stays in the residue, and so does an unreached package.

That last case makes up most of the list, and it is not a bug. The live hummingbird residue has 101 names, with one failure log. If we count `not-reached` as a blocker, we report "101 blockers" and bury the real one. An unreached package has no defect; the next wave builds it.

### 5. The warm host

`scripts/warm-builder.sh` runs a cell on a host that keeps state. The builder needs no changes: `build-chain.sh` skips any package whose exact NVR sits in the local repo. It also uses one mock cache when `MOCK_CACHE_DIR` is set. Those are per-run only when their *directories* are per-run. Point both at a persistent volume:

```
first run     builds the chain, banks every RPM
spec fix      --forget gtk4  drops what that source package produced
next run      rebuilds gtk4 and its dependents; skips the other 580
```

`--forget` must be exact in both directions, since both errors fail silently. If you drop only the main binary, dependents compile against a stale `gtk4-devel`. If you drop by bare prefix, you delete `gtk4-layer-shell` too. `%{SOURCERPM}` answers cleanly; the version-release fallback works for hosts without `rpm(1)`.

The warm host **never publishes**. Its local repo is a bringup workspace, not a repo for consumers. Promotion stays with gated publishers for the reasons in `INCIDENT-repo-wipe-gnome.md`. Get the chain green warm, then let CI build and publish from a clean runner for a repeatable result.

## Where KubeStellar Hive fits

Hive runs agents over a backlog. Triage labels an issue, a fix agent writes a PR in a worktree, and a gate runs tests. Reviewers check for regressions, and merge follows an admin autonomy level. Its model holds that *coverage*, not model choice, earns the next level.

That fits this repo for one clear reason: **our blockers have types, and each type tells us whether the fix is mechanical.**

| Class | Fix | Suits an agent? |
| --- | --- | --- |
| `spec-changelog` | delete hand-written entries under `%autochangelog` | yes — mechanical, and #572 did exactly this across 25 specs |
| `chain-infra` | fix the builder | yes — #576 was two `rm -rf` lines |
| `patch-rejected` | refresh the patch against the imported source | usually |
| `unsatisfied-buildrequires` | add the provider to the order, or pin the repo | sometimes |
| `unconditional-test-buildrequires` | a packaging decision: patch in a `%bcond`, or carry the test dependency | **no** — needs a human |
| `version-blocked` | bump the provider, and everything it breaks | **no** — this is the pango wall |
| `compile-error` | read the code | **no** |
| `unclassified` / `not-reached` | read the log; do not guess | **no** |

So integration does not mean "point Hive at the repo". It means:

1. `converge.yml` keeps **one issue per request**, updated in place, with labels `package-factory` and `hive`. Duplicate build reports make it impossible to tell which is current.
2. The issue body carries typed blockers, so triage reads a field instead of a log.
3. Hive raises autonomy **per class**, not per repo. Start `spec-changelog` and `chain-infra` with hold-gated PRs; keep `version-blocked` and `compile-error` advisory until proven safe.
4. The right gate exists: `required-checks` (2000+ tests and five linters, ~2 minutes). Factory cells stay *out* of it (`tests/test_the_factory_is_not_a_merge_queue_gate.py`). A 2.5-hour gate cannot pass under a 1-hour timeout, as #567 proved three times.

One caveat: we have not run this against Hive yet. The claim is that an agent fleet needs a typed, deduplicated blocker feed behind a fast gate, and this repo has that now. We can see if agents fix the mechanical classes. `docs/FACTORY-STATUS.md` tracks built versus needed with idle days, and the convergence issue posts the served count per run.

## What this does not do

- **It does not make `el10` answer a request.** `el10` has no `gap_measurement`, so its build orders stay hand-edited and `request.py` says so. A contract block and roots manifest add this without a fork. It should start in `mode: exhibit` to diff against the curated order, like the Fedora XFCE row.

- **It does not generalize the fan-out.** `build-chain-fanout.yml` targets hummingbird cells, and `converge` inherits that scope. Any generalization belongs in that file's band blocks (GitHub Actions YAML has no anchors), not this design.

- **It does not publish per band**. That is the largest win left in structure, and we omit it here because of a real hazard. A wave publishes once after band 4 on both arches, so a cancel at band 1 loses everything. If we published each band's *new* RPMs (`fanout-new-<cell>-b<N>-s*`), every band would persist. Yet GitHub concurrency allows one active and one queued job per group, and **cancels a second queued job**. Ten band publishes on `publish-rpms` would cancel one another. One publish job per band across both arches, with band N+1 on band N's publish, avoids that. It also helps cross-shard deps, at the cost of one sync per band. That needs its own change and guards.

## Plan of attack

| # | Step | Status |
| --- | --- | --- |
| 1 | Request front door + release-move safety | this RFC's change |
| 2 | Stack readiness as the objective — ordered stages, contract first | this RFC's change |
| 3 | Convergence loop stopping on the open stage, terminal `packages-ready` | this RFC's change |
| 4 | Typed blocker classification and one refreshed issue per request | this RFC's change |
| 5 | Warm host for the bringup loop | this RFC's change |
| 6 | **Cross-repo handoff**: `packages-ready` dispatches tunaOS's image build and reads the Gate verdict back | **not started — needs write access to `tuna-os/tunaos`** |
| 7 | Version-aware readiness: `simulate-buildroot-resolution.py` as a fourth stage, so `gtk4-4.22.1` stops satisfying `>= 4.23` | not started |
| 8 | Build the contract closure FIRST — the wave currently builds tier order, not stage order | not started |
| 9 | Per-band publish, with the concurrency hazard addressed | not started |
| 10 | `gap_measurement` for el10 in `mode: exhibit` | not started |
| 11 | Hive autonomy raised per blocker class, starting with `spec-changelog` | not started |

Steps 6 and 8 sit between this design and the full ask. **6** joins both repos: today `packages-ready` prints `gh workflow run "Build Hummingbird" -R tuna-os/tunaos -f flavor=gnome` for a human or agent, because this session has read-only access there. **8** aligns build order with staged goals. Today's waves still run in tier order, so the contract stage closes by chance instead of priority. `build-chain.sh --packages-file` aimed at the open stage closure would focus runners on the packages that decide readiness.

## Risks

- **A closed contract stage read as buildable.** Names are not versions; `gtk4-4.22.1` matches the name yet fails `>= 4.23`. `stack_readiness.py` documents this where used, and a test fails if that note vanishes. Otherwise, a reader might treat `packages-ready` as "it will boot".
- **A residue reported as bugs.** Most unserved names are packages the wave never reached. If we count them as blockers, we hide the real one (101 vs 1 on the live residue).
- **A loop that dispatches into a wall.** The `blocked` rule stops this, and `tests/test_convergence_stops_when_it_stops_making_progress.py` checks it. Every wave's `if:` must need `continue` from the last measurement.
- **A `done` from an unreadable index.** `done` ends the loop, so it must never rely on partial data. An unreachable index downgrades it to `blocked`.
- **A cascade blamed on the wrong prefix.** `gtk4-layer-shell` is not `gtk4`, and `-` is a regex word boundary. Mutation tests on the guard catch this.
- **A partial release move.** The three-group table and unclassified-file test stop this. `adopt()` errors instead of a rewrite on a moved declaration.
- **A warm host's local repo drifts from CI**. The warm builder reads its manifest, mock config, and image from `package-builds.yaml`. It ignores flags and never publishes.
