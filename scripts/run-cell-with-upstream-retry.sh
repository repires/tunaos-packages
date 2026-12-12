#!/usr/bin/env bash
# Run one factory cell; if it fails because an upstream mirror or registry
# could not be read, run it ONE more time after a delay (#489, option 2).
#
# Why once, and only for this class: a transient fetch fault (Fedora fcix
# `Curl error (23)`, hummingbird "All mirrors were tried") clears on a plain
# re-run, while mirror skew (openSUSE `not found on medium`) does not clear
# until the snapshot converges. One bounded retry absorbs the first and costs
# one delay on the second. A second failure stays RED -- the cell validated
# nothing, so it must never report green -- and is labelled infra so nobody
# goes looking for a build bug. No continue-on-error, no neutral result.
#
# Build failures are never retried: classification goes through
# classify-chain-failures.py, where a real compile or resolution error wins.
set -uo pipefail

delay=${UPSTREAM_RETRY_DELAY:-300}
out=${OUT_DIR:-"$PWD/.factory/${CELL_ID:?}"}
[[ $out == /* ]] || out="$PWD/$out"
log=$(mktemp)
trap 'rm -f "$log"' EXIT

attempt() {
    bash scripts/run-package-factory-cell.sh 2>&1 | tee "$log"
    return "${PIPESTATUS[0]}"
}

upstream_host() {
    python3 scripts/classify-chain-failures.py --upstream-check \
        "$log" "$out"/artifacts/failure-logs/*.log 2>/dev/null
}

label() {
    local host=$1 note=$2
    echo "::error title=upstream unavailable (infra)::${CELL_ID}: ${host} ${note}"
    if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then
        echo "upstream unavailable (infra): \`${host}\` — \`${CELL_ID}\` ${note}" >> "$GITHUB_STEP_SUMMARY"
    fi
}

attempt
status=$?
((status == 0)) && exit 0

if ! host=$(upstream_host); then
    exit "$status"
fi

label "$host" "failed; re-running once in ${delay}s"
sleep "$delay"
rm -rf "$out/artifacts/failure-logs"
attempt
status=$?
((status == 0)) && exit 0
if host=$(upstream_host); then
    label "$host" "failed again after one re-run; gate stays red (infra, not a build failure)"
    printf 'TUNAOS_UPSTREAM_UNAVAILABLE cell=%s host=%s\n' "$CELL_ID" "$host"
fi
exit "$status"
