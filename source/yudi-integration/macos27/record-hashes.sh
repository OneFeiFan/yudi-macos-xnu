#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# record-hashes.sh — 计算产物哈希并写入 data/expected.env（复现基准）
#
# 用法：WORK=$HOME/macos27-work ./record-hashes.sh
#
# 注意：disk-boot.raw 的哈希是“这一份产物”的指纹；重建后 APFS 元数据/时间戳不同，
# 不保证字节级一致。asif.img / disk.raw 才是字节级复现基准。
set -uo pipefail

ROOT=${ROOT_OVERRIDE:-$(cd "$(dirname "$0")" && pwd)}
WORK=${WORK:-$HOME/macos27-work}
OUT="$ROOT/data/expected.env"
mkdir -p "$ROOT/data"

sha() { [ -f "$1" ] && sha256sum "$1" | cut -d' ' -f1; }

echo "== 记录 $WORK 的产物哈希（133 GB 全读一遍，约 5–8 分钟）"
ASIF=$(sha "$WORK/asif.img")
DISK=$(sha "$WORK/disk.raw")
BOOT=$(sha "$WORK/disk-boot.raw")

{
    echo "# 自动生成于 $(date -Is)"
    echo "# 来源镜像 ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2 (build 26B123)"
    echo "EXPECT_ASIF=35056099328"
    echo "EXPECT_DISK=50000000000"
    [ -n "$ASIF" ] && echo "ASIF_SHA256=$ASIF"
    [ -n "$DISK" ] && echo "DISK_SHA256=$DISK"
    [ -n "$BOOT" ] && echo "BOOT_SHA256=$BOOT"
} > "$OUT"

cat "$OUT"
