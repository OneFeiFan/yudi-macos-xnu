#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Cross-link a one-shot, local memory accounting helper. No privileged actions.
set -euo pipefail
# readelf localizes the Machine field (for example on zh_CN hosts).
export LC_ALL=C
[ "$#" = 1 ] || { echo "usage: bash tools/boot-menu/memory/build.sh NEW_DIR" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
out=$1
mkdir -m 700 -- "$out"
bin=$out/yudi-rec-mem
TMPDIR=$out nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -Os -Wall -Wextra -Werror \
    -fstack-protector-strong -ffunction-sections -fdata-sections -static \
    -Wl,--gc-sections,-z,noexecstack "$here/account.c" -o "$bin"
aarch64-linux-gnu-strip "$bin"
aarch64-linux-gnu-readelf -h "$bin" | grep -q 'Machine:.*AArch64'
if aarch64-linux-gnu-readelf -l "$bin" | grep -q INTERP; then exit 1; fi
python3 -IB - "$here" "$out" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

src, out = map(Path, sys.argv[1:])
root = src.parents[2]
elf = (out/'yudi-rec-mem').read_bytes()
if (elf[:6] != b'\x7fELF\x02\x01' or elf[16:20] != bytes.fromhex('0200b700') or
        b'YUDI_REC_MEM_ACCOUNT_V1' not in elf or b'REC_MEM1 stage=' not in elf):
    raise ValueError('unexpected ELF')
renderer, = re.findall(r'^#define RENDERER "([a-f0-9]{64})"$', (src/'account.c').read_text(), re.M)
record = dict(schema='rec-memory-account-v1', sha256=sha256(elf).hexdigest(), renderer_sha256=renderer,
              inputs={str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest()
                      for p in (src/'account.c', src/'build.sh')})
with (out/'memory.json').open('x') as f:
    print(json.dumps(record, indent=2, sort_keys=True), file=f)
print('REC_MEM1', record['sha256'])
PY
