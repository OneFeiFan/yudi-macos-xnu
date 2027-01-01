#!/bin/bash
# SPDX-License-Identifier: MIT
# Requires a pinned metal-local.sh build with YUDI_STAGE_CACHE=1.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
m=$(realpath "$1/metal")
t="$m/TurnipMetal"
i="$m/out/backend/mesa/include"
test -f "$t/driver/StageCache.h"
o=$(realpath -m "$2")
mkdir -m700 "$o"
g=tools/gpu-native/tests
g++ -std=c++20 -Wall -Werror -O2 -I "$t" -I "$i" "$g/stage-cache.cpp" -lcrypto -o "$o/replay"
"$o/replay" "$(mktemp -d "$o/replay.XXXX")"
python3 -IB - "$t" "$o" <<'PY'
from pathlib import Path
import sys,runpy
t,o=map(Path,sys.argv[1:])
s=(t/'driver/Compiler.mm').read_text()
assert s.count('struct LocalCompiler {')==1
start=s.index('struct LocalCompiler {')
(o/'ProbeCompiler.inc').write_text(s[start:s.index('\n};',start)+3]+'\n')
air=runpy.run_path(str(t/'tests/compiler/air.py'))
code=air['assemble'](air['kernel']('%r0 = add i32 %x0, 17',['i32'],['i32']))
(o/'fixture.h').write_text('static const unsigned char fixture[]={'+','.join(map(str,code))+'};\n')
PY
clang++ -target arm64e-apple-macos26.0 -isysroot "$SDK" -std=c++20 -O2 -fobjc-arc -fno-exceptions \
   -fvisibility=hidden -fstack-protector-strong -Wall -Werror -I "$t" -I "$i" -I "$o" \
   -c "$g/cache-probe.mm" -o "$o/probe.o"
"$PREFIX/bin/arm64-apple-darwin20.0.0-ld" -arch arm64e -platform_version macos 26.0 26.1 \
    -syslibroot "$SDK" -dead_strip -o "$o/cache-probe" "$o/probe.o" -framework Foundation -lobjc -lc++ -lSystem
"$SIGN" sign --config-file /dev/null "$o/cache-probe"
file "$o/cache-probe"
