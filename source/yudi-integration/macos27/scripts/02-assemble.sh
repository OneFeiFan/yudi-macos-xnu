#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# 02-assemble.sh — 编译 bv41 解码器，把 66 层解压拼成一个 ASIF 镜像
#
# 用法：WORK=$HOME/macos27-work ./scripts/02-assemble.sh
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=${WORK:-$HOME/macos27-work}
TSV="$ROOT/data/layers.tsv"
ASIF="$WORK/asif.img"
EXPECT_ASIF=35056099328

# ---- 1. 编译解码器 ----
if [ ! -x "$WORK/bv41" ] || [ "$ROOT/bin/bv41.c" -nt "$WORK/bv41" ]; then
    LIBLZ4=$(ldconfig -p | awk '/liblz4\.so\.1 /{print $NF; exit}')
    [ -n "$LIBLZ4" ] || LIBLZ4=/usr/lib/x86_64-linux-gnu/liblz4.so.1
    [ -f "$LIBLZ4" ] || { echo "找不到 liblz4.so.1（先装 lz4）"; exit 1; }
    echo "== 编译 bv41（$LIBLZ4）"
    gcc -O2 -o "$WORK/bv41" "$ROOT/bin/bv41.c" "$LIBLZ4"
fi

# ---- 2. 逐层解码 + 拼接 ----
echo "== 解码并拼接 $(wc -l < "$TSV") 层 → $ASIF"
: > "$ASIF"
while read -r idx size dig; do
    f="$WORK/layers/$(printf '%02d' "$idx").bin"
    [ -f "$f" ] || { echo "缺少层: $f"; exit 1; }
    "$WORK/bv41" "$f" "$WORK/.part.raw" 2>/dev/null || { echo "解码失败: 层 $idx"; exit 1; }
    got=$(stat -c%s "$WORK/.part.raw")
    [ "$got" = "536870912" ] || [ "$got" = "159490048" ] || {
        echo "层 $idx 解出 $got 字节，不符合 512 MiB / 末块大小"; exit 1; }
    cat "$WORK/.part.raw" >> "$ASIF"
    rm -f "$WORK/.part.raw"
done < "$TSV"

actual=$(stat -c%s "$ASIF")
echo "== asif.img = $actual 字节"
if [ "$actual" != "$EXPECT_ASIF" ]; then
    echo "!! 期望 $EXPECT_ASIF，实际 $actual —— 层序或解码有问题，不要继续"
    exit 1
fi

# ---- 3. 逐层内容校验（能区分“层序错”和“解码错”）----
WORK="$WORK" python3 "$ROOT/lib/check_asif.py"
