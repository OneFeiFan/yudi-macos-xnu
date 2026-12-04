#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# 01-fetch.sh — 从 GHCR 下载全部 disk 层（可续传、token 共享、逐层 SHA256）
#
# 用法：
#   P=6 WORK=$HOME/macos27-work ./scripts/01-fetch.sh
#
# 依赖：curl jq python3 sha256sum
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=${WORK:-$HOME/macos27-work}
REPO=${REPO:-cirruslabs/macos-golden-gate-vanilla}
TSV="$ROOT/data/layers.tsv"
TOKEN_FILE="$WORK/.token"
CURL=${CURL:-curl}
PY=${PY:-python3}

mkdir -p "$WORK/layers"

get_token() {
    local ts tok now
    now=$(date +%s)
    if [ -s "$TOKEN_FILE" ]; then
        read -r ts tok < "$TOKEN_FILE" || true
        if [ -n "${tok:-}" ] && [ $((now - ts)) -lt 240 ]; then
            TOKEN=$tok; return 0
        fi
    fi
    tok=$($CURL -s --max-time 30 \
              "https://ghcr.io/token?scope=repository:${REPO}:pull" \
          | $PY -c "import sys,json;print(json.load(sys.stdin)['token'])" 2>/dev/null)
    [ -n "${tok:-}" ] || return 1
    ( umask 077; echo "$now $tok" > "$TOKEN_FILE.$$" ) && mv -f "$TOKEN_FILE.$$" "$TOKEN_FILE"
    TOKEN=$tok
}

fetch_one() {
    local idx=$1 size=$2 dig=$3
    local f="$WORK/layers/$(printf '%02d' "$idx").bin" attempt cur sum

    for attempt in $(seq 1 100); do
        cur=0
        [ -f "$f" ] && cur=$(stat -c%s "$f")
        if [ "$cur" -eq "$size" ]; then
            sum=$(sha256sum "$f" | cut -d' ' -f1)
            if [ "sha256:$sum" = "$dig" ]; then
                echo "ok    $idx  ($((size / 1048576)) MiB)"
                return 0
            fi
            echo "hash  $idx mismatch -> 重下"
            rm -f "$f"
        fi

        if ! get_token; then sleep $((5 + RANDOM % 10)); continue; fi

        $CURL -sS -L --fail --retry 2 --retry-all-errors \
              --connect-timeout 20 --speed-limit 4096 --speed-time 25 \
              -C - -H "Authorization: Bearer $TOKEN" -o "$f" \
              "https://ghcr.io/v2/${REPO}/blobs/${dig}" 2>>"$WORK/fetch.err"

        if [ $? -ne 0 ]; then sleep $((2 + RANDOM % 6)); fi
    done

    echo "FAIL  $idx"
    return 1
}

if [ "${1:-}" = "--one" ]; then
    shift
    fetch_one "$@"
    exit $?
fi

echo "== 下载 $(wc -l < "$TSV") 层 → $WORK/layers (P=${P:-6})"
cat "$TSV" | xargs -P "${P:-6}" -n 3 bash "$0" --one
echo "== 校验层文件"
$PY "$ROOT/lib/check_layers.py" && $PY "$ROOT/lib/check_layer_hashes.py"
