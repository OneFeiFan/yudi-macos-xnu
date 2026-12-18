#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Offline Linux build. No device, guest bundle, relay or network listener.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build.sh OUTPUT [HOST_LIB_DIRECTORY]}
mkdir -p "$out"
out=$(cd "$out" && pwd)
inc="$here/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
python3 "$here/gen.py" "$inc/xnu_m2v.h" "$out"
flags=(-std=gnu11 -O2 -g -Wall -Werror=implicit-function-declaration -Wno-unused-function -I"$out" -I"$inc" -pthread)
cc=${CC:-cc}
client=("$here/client.c")
server=("$out/server.o")
if [[ ${YUDI_TEST_XNU:-0} == 1 ]]; then
    # Build the real Linux backend separately, never linking it to the model.
    "$cc" "${flags[@]}" -fPIC -c "$here/xnu-map.c" -o "$out/xnu-map.o"
    flags+=(-DXR_XNU_MAP -DXR_MAP_TEST)
    "$cc" "${flags[@]}" "$here/check-map.c" "$here/xnu-map.c" -o "$out/check-map"
    client+=("$here/xnu-view.c" "$here/test-xnu.c")
    "$cc" "${flags[@]}" -DXR_TEST_HOST -c "$here/test-xnu.c" -o "$out/test-xnu.o"
    "$cc" "${flags[@]}" -fPIC -c "$here/xnu-map.c" -o "$out/test-map.o"
    server+=("$out/test-xnu.o" "$out/test-map.o")
fi
"$cc" "${flags[@]}" -fPIC -shared -Wl,-z,defs "${client[@]}" -o "$out/libxnu_m2v_remote.so"
"$cc" "${flags[@]}" -c "$here/server.c" -o "$out/server.o"
for name in t2 t3 bgra release; do
    "$cc" "${flags[@]}" "$here/$name.c" -L"$out" -lxnu_m2v_remote -Wl,-rpath,'$ORIGIN' -o "$out/$name-remote"
done
build_surface() {
    local name=$1
    shift
    "$cc" "${flags[@]}" "$@" "$here/surface.c" -L"$out" -lxnu_m2v_remote -Wl,-rpath,'$ORIGIN' -o "$out/$name-remote"
}
build_surface surface
build_surface tight -DTIGHT_ROWS
build_surface gap -DCONTROL_PITCH=320
build_surface rows -DCONTROL_PITCH=256
"$cc" "${flags[@]}" "$here/check-fd.c" -o "$out/check-fd"
if [[ $# == 2 ]]; then
    lib=$(cd "$2" && pwd)
    test -f "$lib/libxnu_m2v.so"
    if [[ ! "$lib/libxnu_m2v.so" -ef "$out/libxnu_m2v.so" ]]; then
        install -m 0755 "$lib/libxnu_m2v.so" "$out/libxnu_m2v.so"
    fi
    if [[ ${YUDI_TEST_XNU:-0} == 1 ]]; then
        # Fail at link time if the Linux library lacks the DMA16 entry point.
        "$cc" -shared "$out/xnu-map.o" -L"$out" -lxnu_m2v -pthread -Wl,-z,defs -Wl,-rpath,'$ORIGIN' -o "$out/libxnu_m2v_map.so"
    fi
    "$cc" "${server[@]}" -L"$out" -lxnu_m2v -pthread -Wl,-rpath,'$ORIGIN' -o "$out/xm2v-server"
    for name in bgra host-release; do
        "$cc" "${flags[@]}" "$here/$name.c" -L"$out" -lxnu_m2v -Wl,-rpath,'$ORIGIN' -o "$out/$name-local"
    done
fi
