#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Adapted from xnulinux-gpu macos27/scripts/03-asif2raw.sh.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
work=$1
python=$2
disk="$work/disk.raw"
expected_size=50000000000

"$python" "$root/bin/asif2raw.py" "$work/asif.img" "$disk" "$expected_size"

# Preserve the upstream ASIF backup-GPT repair for a disk with a zero-filled tail.
last_lba=$((expected_size / 512 - 1))
signature=$(dd if="$disk" bs=512 skip="$last_lba" count=1 status=none | head -c 8 | tr -d '\000')
if [ "$signature" != "EFI PART" ]; then
    printf '%s\n' "Backup GPT missing at the final LBA; rebuilding it from the primary GPT"
    sgdisk -e "$disk"
fi
