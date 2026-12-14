#!/usr/bin/env bats
# BATS tests for contrib/tuna-os.repo — the yum repo file fetched at
# image-build time by tunaOS's build_scripts/desktop/xfce.sh and written to
# /etc/yum.repos.d/.

REPO_ROOT="$(cd "${BATS_TEST_DIRNAME}/../.." && pwd)"
REPO_FILE="${REPO_ROOT}/contrib/tuna-os.repo"

@test "tuna-os.repo: exists" {
  run test -f "${REPO_FILE}"
  [ "$status" -eq 0 ]
}

@test "tuna-os.repo: declares a gpgkey" {
  run grep '^gpgkey=' "${REPO_FILE}"
  [ "$status" -eq 0 ]
}

# Verify packages and their repository index independently.
@test "tuna-os.repo: enables gpgcheck" {
  run grep -c '^gpgcheck=1$' "${REPO_FILE}"
  [ "$output" -eq 1 ]
  run grep -c '^gpgcheck=0$' "${REPO_FILE}"
  [ "$output" -eq 0 ]
}

@test "tuna-os.repo: enables repo_gpgcheck" {
  run grep -c '^repo_gpgcheck=1$' "${REPO_FILE}"
  [ "$output" -eq 1 ]
  run grep -c '^repo_gpgcheck=0$' "${REPO_FILE}"
  [ "$output" -eq 0 ]
}
