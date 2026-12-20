#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Separate experiment. Never modify or select the stock B13 build.
set -euo pipefail
s=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$s/../../.." && pwd)
output=${1:?new GLD shader build directory}
mkdir -p "$(dirname "$output")"
target=$(cd "$(dirname "$output")" && pwd)/$(basename "$output")
test ! -e "$target"
# B13 validates the base sources before applying its own overlay. The
# generator requires the destination to be outside that input snapshot.
python3 -B - "$repo" "$target" <<'PY'
import shutil,sys,subprocess,tempfile
from pathlib import Path
src,out=map(Path,sys.argv[1:])
with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
    root=Path(tmp)
    for rel in ("source/xnulinux/gpu","tools/gpu-b13"):
        if (src/rel).resolve() in root.resolve().parents:
            raise ValueError("Output must not nest under a build input")
        shutil.copytree(src/rel,root/rel,ignore=shutil.ignore_patterns(".git","target","__pycache__"))
    subprocess.run([sys.executable,"-B",root/"tools/gpu-b13/prepare.py",out],check=True)
PY
cd "$target"
git apply --no-index --check "$s/apple-gld.patch"
git apply --no-index "$s/apple-gld.patch"
plugin=source/xnulinux/gpu/xnu-cpu-metal/src/xnu-cpu-metal-bundle
cp "$s"/gld-*.inc "$s/gld-metadata.h" "$plugin/"
printf 'GLD lab source prepared in %s\n' "$target"
