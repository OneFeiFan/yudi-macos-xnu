#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# 03-asif2raw.sh — ASIF → raw，并确保备份 GPT 在盘尾
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=${WORK:-$HOME/macos27-work}
DISK=${DISK:-$WORK/disk.raw}
EXPECT_DISK=50000000000

echo "== ASIF → raw（带尺寸断言）"
python3 "$ROOT/bin/asif2raw.py" "$WORK/asif.img" "$DISK" "$EXPECT_DISK"

size=$(stat -c%s "$DISK")
echo "== disk.raw = $size 字节"
[ "$size" = "$EXPECT_DISK" ] || { echo "!! 大小不对，停止"; exit 1; }

# 备份 GPT 是否在盘尾
last_lba=$(( (EXPECT_DISK / 512) - 1 ))
sig=$(dd if="$DISK" bs=512 skip="$last_lba" count=1 2>/dev/null | head -c 8)
echo "== 备份 GPT @LBA $last_lba: ${sig:-<空>}"
if [ "$sig" != "EFI PART" ]; then
    echo "== 备份 GPT 不在盘尾，重建"
    sgdisk -e "$DISK"
fi

sgdisk -v "$DISK" || true
echo "== OK: $DISK"
