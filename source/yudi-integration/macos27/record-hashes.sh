#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# Only record this work directory's hashes. Never rewrite the repository lock.
set -euo pipefail
cd "${WORK:-$HOME/macos27-work}"
for file in asif.img disk.raw preboot.img; do
    if [[ -f "$file" ]]; then sha256sum "$file"; fi
done
