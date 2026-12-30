#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# TurnipMetal's own kernel tests on this directory's rings and address space.
# usage: run.sh TURNIPMETAL [kgsl|gpu-device ...]
set -euo pipefail
t=$(realpath "$1"); shift
here=$(realpath "$(dirname "$0")")
out=$(mktemp -d); trap 'rm -rf "$out"' EXIT
mkdir -p "$out"/host/{IOKit,libkern/c++} "$out/obj"
for h in IOKit/{IOTypes,IOReturn,IOLib,IOBufferMemoryDescriptor}.h libkern/c++/OSObject.h; do echo '#include "GpuHost.h"' > "$out/host/$h"; done
# kernel/*.cpp include "GpuSpace.h" from their own directory, so they are
# copied next to ours.
cp "$t"/kernel/Gpu{Device,Memory,Residency,Scheduler,SurfaceCache}.cpp "$t"/kernel/*.h "$out/"
cp "$here"/../guest/{GpuSpace,KgslPort,KgslRings}.{h,cpp} "$out/"
sed -i 's|"\.\./wire\.h"|"'"$here"'/../wire.h"|; s|"\.\./gpu_abi\.h"|"'"$t"'/gpu_abi.h"|' "$out"/*.h "$out"/*.cpp
python3 -IB - "$here/../guest/stage.py" "$out" <<'PYWRITER'
import runpy, sys
from pathlib import Path
runpy.run_path(sys.argv[1])['writer'](Path(sys.argv[2]))
PYWRITER
san='-O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined -fno-sanitize-recover=all'
flags="-DGPU_HOST_TEST $san -isystem $out/host -I$here -I$out -I$t/tests/kernel -I$t/kernel/ArmSmmu4K -I$t"
cc -std=gnu11 $san -c "$here/../host/serve.c" -o "$out/obj/serve.o"
for f in "$out"/{Gpu,Kgsl}*.cpp "$t/tests/kernel/HostSched.cpp"; do c++ -std=c++23 $flags -c "$f" -o "$out/obj/$(basename "$f" .cpp).o"; done
python3 -B "$here/upstream.py" "$t" "$out"
[[ $# -gt 0 ]] || set -- kgsl gpu-device
for n; do
    from=$out; [[ $n != kgsl && $n != scanout-writer ]] || from=$here
    extra=()
    if [[ $n == kgsl ]]; then extra+=(-Wl,--wrap=_Z10GpuSleepUsj); fi
    c++ -std=c++23 $flags "$from/$n.cpp" "$out"/obj/*.o -pthread "${extra[@]}" -o "$out/t"
    echo "== $n"
    ASAN_OPTIONS=detect_leaks=0 "$out/t"
done
