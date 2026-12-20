#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build a direct Linux endpoint separately from the two-process test model.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build-ring-host.sh OUTPUT HOST_LIB_DIRECTORY [--model]}
lib=${2:?missing host library directory}
mkdir -p "$out"
out=$(cd "$out" && pwd)
inc="$here/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
cc=${CC:-cc}
python3 "$here/gen.py" "$inc/xnu_m2v.h" "$out"
common=(-std=gnu11 -O2 -Wall -Werror -Wno-unused-function -DXR_RING -DXR_XNU_MAP -I"$out" -I"$inc" -pthread)
if [[ ! "$lib/libxnu_m2v.so" -ef "$out/libxnu_m2v.so" ]]; then
    install -m 0755 "$lib/libxnu_m2v.so" "$out/libxnu_m2v.so"
fi
cd "$here"
link=(-L"$out" -Wl,-z,defs -Wl,-rpath,'$ORIGIN')
host=(hostcall.c server.c xnu-map.c)
"$cc" "${common[@]}" "${host[@]}" "${link[@]}" -lxnu_m2v -o "$out/xm2v-hostcall"
if [[ ${3:-} == --model ]]; then
    common+=(-DXR_MAP_TEST)
    "$cc" "${common[@]}" -DXR_TEST_HOST "${host[@]}" test-xnu.c "${link[@]}" -lxnu_m2v -o "$out/xm2v-model"
    "$cc" "${common[@]}" -DXR_TEST_HOST check-ring-render.c xnu-map.c test-xnu.c "${link[@]}" -lxnu_m2v -o "$out/check-ring-render"
    "$cc" "${common[@]}" -DXR_TEST_HOST check-decoder-tune.c xnu-map.c test-xnu.c "${link[@]}" -lxnu_m2v -o "$out/check-decoder-tune"
    "$cc" "${common[@]}" -fPIC -shared client.c xnu-view.c test-xnu.c -Wl,-z,defs -o "$out/libxnu_m2v_remote.so"
    for probe in surface release; do
        "$cc" "${common[@]}" "$probe.c" "${link[@]}" -lxnu_m2v_remote -o "$out/$probe-remote"
    done
    "$cc" "${common[@]}" check-ring.c -o "$out/check-ring"
fi
