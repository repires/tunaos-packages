# Withdrawing a shadowed package

## The problem

A target's gap report builds `(desktop closure)` minus `(what upstream ships)`. Once upstream adopts a package, this factory stops its rebuild. That handles only half of an upstream publish: **nothing withdrew the copy already in our repo**. The build order shrinks, while the served index keeps the stale rebuild at its old version indefinitely.

That would not matter if version comparison picked the winner. It does not. Desktop manifests enable a target's rebuild repo at `priority: 5`, and dnf's `priority` is **absolute**, not a tie-break. A package from a repo with higher priority wins, even when a lower-priority repo (upstream) offers a newer build. When both repos carry a name, ours installs — and when ours is older, upstream's fix never reaches the image. See [tunaos-packages#525](https://github.com/tuna-os/tunaos-packages/issues/525).

`scripts/check-upstream-shadowing.py` runs in `upstream-drift.yml` to catch this. It compares a target's served index against its declared upstream index and flags every name where ours is older.

## The remedy is exclusion, not deletion

If you delete the stale RPM from the live bucket, you cause the exact mistake that [#124 / INCIDENT-repo-wipe-gnome](../INCIDENT-repo-wipe-gnome.md) warns against. Also, the NEVER SHRINK guard in `scripts/publish-rpm-wave.sh` blocks any publish whose local tree shrinks below the synced tree. That guard cannot tell an intentional delete apart from a wipe bug, so it refuses both.

We do not need to cross that guard. `createrepo_c -x PATTERN` omits a file from repodata **and leaves the file on disk**:

- the RPM stays in the synced tree where it was;
- `count_rpms` (what NEVER SHRINK checks) still counts the RPM, so the guard never blocks a withdrawal;
- the served index drops the withdrawn build, so consumers install upstream's copy from upstream's unprioritized repo.

Delete the manifest entry below to restore the package on the next publish. The file never left, so `createrepo_c` indexes it again. This uses no bucket deletion, no destructive tool, and no new credential. Publication stays in trusted GitHub environments only, as [`CONTRIBUTING.md`](../CONTRIBUTING.md#pull-requests) states.

## How to withdraw a package

1. Run `python3 scripts/check-upstream-shadowing.py --target <target>` to get the shadowed `package` and `served_evr`. (Or read the `upstream-shadowing-<target>` artifact from `upstream-drift.yml`.)
2. Add one entry per `(name, evr)` under that target in `manifests/withdrawn-packages.yaml`:

   ```yaml
   targets:
     hummingbird:
       - name: sudo
         evr: "1.9.17-1.p2.fc43"
         reason: "public-hummingbird ships 1.9.17-16.p2.3.hum1 (#525)"
   ```

   We pin both `name` **and** `evr` on purpose. Gap checks already stop rebuilds of names that upstream ships, so this entry matches only the stale build. A later rebuild at a new `evr` (if upstream drops the package or this factory catches up) uses a new glob. That new build publishes normally without accidental suppression.
3. Open a PR. `tests/test_withdrawn_packages.py` checks target names, duplicates, and globs in `name`/`evr`. After merge, `scripts/check-upstream-shadowing.py` reports `(name, evr)` as `withdrawn, pending publish` instead of a failure. The drift check stays green without a wait for the next publish.
4. The change takes effect on the **next publish** for that target's prefix. For `hummingbird`, both `build-chain-fanout.yml` and `publish-build-chain-rpms.yml` (`hummingbird-x86_64` / `hummingbird-aarch64` in `manifests/package-builds.yaml`) reach the same prefix. Both plan excludes from this manifest via `scripts/plan-withdrawn-excludes.py`, so both honor the withdrawal.

You only need to merge the manifest entry. Publication remains a manual, dispatch-only human action (`docs/PACKAGE_FACTORY.md` forbids automatic triggers for publication). This flow uses that existing dispatch instead of a new trigger.

## Removing an entry

Delete the entry once `served_evr` from `check-upstream-shadowing.py` no longer matches. This happens when a new publish updates the build past upstream, or when the name leaves the overlap.

## What this does not cover

- **We do not simulate reverse dependencies for withdrawals.** NEVER BREAK RDEPS in `publish-rpm-wave.sh` checks a *staged wave*, not removals from repodata. Risk is low because upstream's repo still serves the package name to consumers. However, an exact-version `Requires:` on a withdrawn NEVRA in the same repo will fail only at install time. One manifest edit and one publish reverse the withdrawal.
- **This is per target, not per architecture.** `check-upstream-shadowing.py` measures the architecture implied by a target's `r2_path` (`x86_64` for `hummingbird` today). An entry's glob omits architecture on purpose, so it hides `(name, evr)` on all architectures that published it. Nothing measures `aarch64` separately to confirm an exclusion there.
