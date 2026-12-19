#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# A source-only check with the production C encoder, Rust decoder and timer.
set -euo pipefail
tests=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$tests/../.." && pwd)
wire="$root/source/xnulinux/gpu/xnu-m2v-remote"
inc="$wire/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
export PYTHONOPTIMIZE=0
python3 -B - "$tests" "$root" "$wire" "$inc" <<'PY'
from pathlib import Path
import os, subprocess, sys, tempfile
tests, root, wire, inc = map(Path, sys.argv[1:])
with tempfile.TemporaryDirectory() as folder:
    stage = Path(folder)
    (stage / "tests").mkdir()
    def run(*parts):
        subprocess.run(parts, cwd=stage, check=True)
    run(sys.executable, "-B", wire / "gen.py", inc / "xnu_m2v.h", stage)
    run(os.environ.get("CC", "cc"), "-I", stage, "-I", wire, "-I", inc,
        "-pthread", "-DXR_RING", "-DXR_XNU_MAP", "-DXR_MAP_TEST", "-std=gnu11",
        "-O2", "-Werror", "-fPIC", "-shared", tests / "wire.c", wire / "xnu-view.c",
        wire / "test-xnu.c", "-o", "tests/wire.so")
    for src in (wire / "host_render.rs", tests / "record.rs"):
        (stage / src.name).write_bytes(src.read_bytes())
    run("rustc", "--edition=2021", "--crate-type=cdylib", "-O", "record.rs",
        "-o", "tests/pair.so")
    run(sys.executable, "-B", tests / "pair.py")
    run(sys.executable, "-B", tests / "timer.py",
        root / "source/xnulinux/kexts/XnuDisplay/XnuDisplay.cpp")
PY
