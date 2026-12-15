#!/usr/bin/env bash
# Record SHA512 source hashes for one package directory.
# Usage: ./scripts/record-source-hashes.sh <package_dir>

set -euo pipefail

pkg_dir="${1:-}"
if [[ -z "$pkg_dir" ]]; then
    echo "Usage: $0 <package_dir>" >&2
    exit 1
fi

if [[ ! -d "$pkg_dir" ]]; then
    echo "Error: package directory does not exist: $pkg_dir" >&2
    exit 1
fi

python3 "$(dirname "$0")/generate_sources.py" "$pkg_dir"