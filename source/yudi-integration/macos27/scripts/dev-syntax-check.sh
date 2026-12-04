#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# dev-syntax-check.sh — 检查工具链自身的语法（不含任何下载/转换动作）
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
fail=0

for f in "$ROOT"/scripts/*.sh "$ROOT"/verify.sh "$ROOT"/record-hashes.sh; do
    [ -f "$f" ] || continue
    if bash -n "$f"; then
        echo "OK   bash  $(basename "$f")"
    else
        echo "FAIL bash  $(basename "$f")"; fail=1
    fi
done

for f in "$ROOT"/lib/*.py "$ROOT"/bin/*.py; do
    [ -f "$f" ] || continue
    if python3 -c 'import sys; compile(open(sys.argv[1]).read(), sys.argv[1], "exec")' "$f"; then
        echo "OK   py    $(basename "$f")"
    else
        echo "FAIL py    $(basename "$f")"; fail=1
    fi
done

echo
[ "$fail" = 0 ] && echo "SYNTAX_OK" || echo "SYNTAX_FAIL"
exit "$fail"
