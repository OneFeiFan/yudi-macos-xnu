#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Compile the paired kernel; never package a boot image or operate a device.
set -euo pipefail
here=$(dirname "$(realpath -e "$0")")
repo=$(realpath -e "$here/../../../..")
w=$(realpath -e "$1")
jobs=${JOBS:-8}
[[ "$w" == "$repo"/out/* && "$w" != *' '* && $jobs =~ ^[1-9][0-9]*$ ]]
[[ ! -e $w/out && ! -L $w/out && ! -L $w/src ]]
cd "$w"
src=$w/src
ack=$(dirname "$(realpath -e "$src"/prebuilts-master)")
for x in prebuilts-master prebuilts tools; do
    test "$(realpath -e "$src/$x")" = "$ack/$x"
done
python3 -IB - "$here" <<'PY'
import json, sys, runpy
from pathlib import Path
h=runpy.run_path(str(Path(sys.argv[1])/'host.py'))
meta=json.loads(Path("fit.json").read_text())
assert meta['commit']==h['COMMIT'] and meta['tree']==h['TREE']
assert meta['project']==h['digest'](h['HERE']/'host.py')
assert meta['changes']['drivers/fki/fki_fill.h']==h['digest'](h['HERE']/'fki_fill.h')
for n,expected in (h['LOCK']|meta['changes']).items():
    assert h['digest'](Path('src/common')/n)==expected,n
PY
mkdir -m700 out
nice -n 15 bwrap --ro-bind /usr /usr --ro-bind /etc /etc --symlink usr/bin /bin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/sbin /sbin \
    --proc /proc --dev /dev --tmpfs /tmp --dir /tmp/home --ro-bind /sys /sys \
    --unshare-net --unshare-pid --die-with-parent --ro-bind "$ack" "$ack" \
    --bind "$src" "$src" --bind "$w/out" "$w/out" --chdir "$src" \
    /usr/bin/env -i PATH=/usr/bin:/usr/sbin:/bin HOME=/tmp/home LC_ALL=C.UTF-8 \
    SOURCE_DATE_EPOCH="$(cat src/source-epoch)" OUT_DIR="$w/out" \
    BUILD_CONFIG=common/build.config.gki.aarch64 KMI_SYMBOL_LIST_STRICT_MODE=1 \
    bash -ec 'sha256sum -c toolchain.sha256; bash build/build.sh -j"$1"' fit "$jobs" \
    >compile.log 2>&1 || { tail -18 compile.log; exit 1; }
sha256sum out/dist/{Image,vmlinux.symvers,vmlinux} out/common/{.config,Module.symvers} >kernel.sha256
cat kernel.sha256
