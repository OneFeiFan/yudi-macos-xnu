#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# verify.sh — 端到端校验：大小 + 哈希 + GPT + 逐层 digest
#
# 用法：
#   WORK=$HOME/macos27-work ./verify.sh                  # 全量
#   WORK=$HOME/macos27-work ./verify.sh --fast           # 跳过哈希（50 GB 太慢）
set -uo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
WORK=${WORK:-$HOME/macos27-work}
FAST=0
[ "${1:-}" = "--fast" ] && FAST=1

fail=0
pass() { echo "  PASS  $*"; }
bad()  { echo "  FAIL  $*"; fail=1; }

echo "== 1. 层文件"
if [ -d "$WORK/layers" ] && [ -n "$(ls -A "$WORK/layers" 2>/dev/null)" ]; then
    WORK="$WORK" python3 "$ROOT/lib/check_layers.py" >/dev/null && pass "layers 完整" || bad "layers 缺失/大小不符"
else
    echo "  SKIP  layers 不存在（可删，不影响已生成盘的校验）"
fi

echo "== 2. asif.img"
if [ -f "$WORK/asif.img" ]; then
    sz=$(stat -c%s "$WORK/asif.img")
    [ "$sz" = "35056099328" ] && pass "asif.img 大小 $sz" || bad "asif.img 大小 $sz（期望 35056099328）"
    WORK="$WORK" python3 "$ROOT/lib/check_asif.py" >/dev/null && pass "逐层 digest 全对" || bad "逐层 digest 不匹配"
else
    echo "  SKIP  asif.img 不存在"
fi

echo "== 3. disk.raw"
if [ -f "$WORK/disk.raw" ]; then
    sz=$(stat -c%s "$WORK/disk.raw")
    [ "$sz" = "50000000000" ] && pass "disk.raw 大小 $sz" || bad "disk.raw 大小 $sz（期望 50000000000）"

    sig=$(dd if="$WORK/disk.raw" bs=512 skip=1 count=1 2>/dev/null | head -c8)
    [ "$sig" = "EFI PART" ] && pass "主 GPT" || bad "主 GPT"

    last=$(( 50000000000 / 512 - 1 ))
    sig=$(dd if="$WORK/disk.raw" bs=512 skip="$last" count=1 2>/dev/null | head -c8)
    [ "$sig" = "EFI PART" ] && pass "备份 GPT @LBA $last" || bad "备份 GPT 缺失（经典截断故障）"

    if [ -f "$ROOT/data/expected.env" ]; then
        # shellcheck disable=SC1091
        source "$ROOT/data/expected.env"
        if [ "$FAST" = 0 ] && [ -n "${DISK_SHA256:-}" ]; then
            echo "  ... 计算 disk.raw 的 sha256（约 2–4 分钟）"
            got=$(sha256sum "$WORK/disk.raw" | cut -d' ' -f1)
            [ "$got" = "$DISK_SHA256" ] && pass "disk.raw sha256 与记录一致" \
                || bad "disk.raw sha256=$got ≠ $DISK_SHA256"
        fi
    fi
else
    echo "  SKIP  disk.raw 不存在"
fi

echo "== 4. 最终盘"
if [ -f "$WORK/disk-boot.raw" ]; then
    sz=$(stat -c%s "$WORK/disk-boot.raw")
    [ "$sz" = "50000000000" ] && pass "disk-boot.raw 大小 $sz" || bad "disk-boot.raw 大小 $sz"
    if [ -f "$ROOT/data/expected.env" ]; then
        # shellcheck disable=SC1091
        source "$ROOT/data/expected.env"
        if [ "$FAST" = 0 ] && [ -n "${BOOT_SHA256:-}" ]; then
            echo "  ... 计算 disk-boot.raw 的 sha256（约 2–4 分钟）"
            got=$(sha256sum "$WORK/disk-boot.raw" | cut -d' ' -f1)
            [ "$got" = "$BOOT_SHA256" ] && pass "disk-boot.raw sha256 与记录一致" \
                || bad "disk-boot.raw sha256=$got ≠ $BOOT_SHA256"
        fi
    fi
else
    echo "  SKIP  disk-boot.raw 不存在"
fi

echo
[ "$fail" = 0 ] && echo "ALL_CHECKS_PASS" || echo "SOME_CHECKS_FAILED"
exit "$fail"
