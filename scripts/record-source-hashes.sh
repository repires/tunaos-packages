#!/usr/bin/env bash
# Record SHA512 hashes for every Source: URL in every spec file.
#
# This is the maintenance command for issue #1031: run it after a version
# bump (e.g. a Renovate PR) to regenerate all `sources` files from the
# downloaded archives. It downloads each Source archive once, computes
# sha512sum, and writes/updates the package's `sources` file in the
# existing dist-git format (`SHA512 (filename) = hash`).
#
# Usage:
#   scripts/record-source-hashes.sh [--wheel] [--fedora] [--epel]
#
# Flags pass through to the Python recorder. By default, all specs under
# src/ are processed. The Python script does one package per invocation
# when a path is given, or all packages under src/ when no path is given.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
python3 "${SCRIPT_DIR}/record-source-hashes.py" "$@"