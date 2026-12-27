#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: wire.sh OUTPUT [--arm64 | --air AIR_BUILD MESA]}
mkdir -p "$out"
out=$(realpath "$out")
# Use the paired B13 overlay and the same header generator as the desktop.
# None of the Rust bridge or the loan service is linked into this probe.
python3 -B "$here/../prepare.py" --fki-loans "$out/paired"
b="$out/paired/source/xnulinux/gpu/xnu-m2v-remote"
inc="$b/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
python3 -B "$b/gen.py" "$inc/xnu_m2v.h" "$out" >"$out/generated.log"
# Apply the experimental hook only to the generated test client.
patch --batch --fuzz=0 -s -o "$out/client.c" "$b/client.c" < "$here/client.patch"
sources=("$here/fixture.c" "$b/xnu-view.c" "$b/test-xnu.c")
args=(-std=gnu11 -O2 -Wall -Werror -Wno-unused-function -DXR_RING -DXR_XNU_MAP
      -DXR_MAP_TEST -I"$out" -I"$inc" -I"$b" -pthread -ffunction-sections -fdata-sections)
if [[ ${2:-} == --arm64 ]]; then
    for file in "${sources[@]}"; do
        aarch64-linux-gnu-gcc "${args[@]}" -c "$file" -o "$out/$(basename "$file" .c).o"
    done
    aarch64-linux-gnu-ar rcs "$out/libfixture.a" "$out"/{fixture,xnu-view,test-xnu}.o
elif [[ ${2:-} == --air ]]; then
    air=$(realpath "${3:?path to native air.sh output}")
    mesa=$(realpath "${4:?path to ARM build mesa directory}")
    icd=${LVP_ICD:-/usr/share/vulkan/icd.d/lvp_icd.x86_64.json}
    test -f "$icd"
    python3 -B "$here/check-lvp.py" "$out/check-lvp.cc"
    c++ -std=c++17 -O2 -I"$here" -I"$mesa/include" -I"$mesa/src/freedreno/vulkan" \
        -Wall -Werror -Wno-missing-field-initializers -fsanitize=address,undefined \
        -fno-sanitize-recover=all -c "$out/check-lvp.cc" -o "$out/lvp.o"
    cc "${args[@]}" -DXR_CPU_AIR -fsanitize=address,undefined -fno-sanitize-recover=all \
        -no-pie "${sources[@]}" "$out/lvp.o" "$air/libyudi_tu_air.a" -ldl -lm \
        -lstdc++ -l:libvulkan.so.1 -o "$out/check-air-pass"
    export VK_ICD_FILENAMES="$icd" VK_DRIVER_FILES="$icd" XDG_RUNTIME_DIR="$out"
    unset YUDI_TEST_DROP_RECEIPT
    "$out/check-air-pass" --air "$air/red.air"
    YUDI_TEST_DROP_RECEIPT=1 "$out/check-air-pass" --air "$air/red.air"
else
    cc "${args[@]}" -DXR_CHECK_DIRECT -fsanitize=address,undefined -fno-sanitize-recover=all \
        -no-pie "${sources[@]}" -o "$out/check"
    "$out/check"
fi
