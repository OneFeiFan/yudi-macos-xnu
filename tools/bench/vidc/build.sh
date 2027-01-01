#!/bin/bash
# SPDX-License-Identifier: MIT
# One synthetic HEVC IDR. No device access.
set -euo pipefail
umask 077
here=$(dirname "$(realpath "$0")")
out=${1:?output directory}
mkdir -p "$out"
${CC:-aarch64-linux-gnu-gcc} -std=gnu11 -static -O2 -Wall -Wextra -Werror "$here/vidc-test.c" -o "$out/vidc-test"
cd "$out"
python3 - <<'PY'
from pathlib import Path
rows = [bytes([64+i])*320+bytes([176+i])*320 for i in (0,24)]
Path('input.yuv').write_bytes(rows[0]*192+rows[1]*192+bytes([128])*(640*192))
PY
ffmpeg -loglevel error -nostdin -y -f rawvideo -pix_fmt yuv420p -s 640x384 -r 30 -i input.yuv -frames:v 1 \
   -c:v libx265 -preset ultrafast -x265-params 'pools=none:frame-threads=1:log-level=error:aud=1:keyint=1:repeat-headers=1:bframes=0:qp=16' -f hevc test.hevc
ffmpeg -loglevel error -nostdin -y -i test.hevc -pix_fmt yuv420p -f rawvideo decoded.yuv
python3 - <<'PY'
from pathlib import Path
raw=Path("decoded.yuv").read_bytes()
truth=Path("input.yuv").read_bytes()
if len(raw)!=len(truth) or any(abs(raw[i]-b)>3 for i,b in enumerate(truth)):
    raise ValueError('HEVC reference mismatch')
print('HEVC reference OK')
PY
sha256sum vidc-test test.hevc
