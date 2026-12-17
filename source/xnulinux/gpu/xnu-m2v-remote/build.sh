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
"$cc" "${flags[@]}" -fPIC -shared -Wl,-z,defs "$here/client.c" -o "$out/libxnu_m2v_remote.so"
"$cc" "${flags[@]}" -c "$here/server.c" -o "$out/server.o"
for name in t2 t3 bgra; do
    "$cc" "${flags[@]}" "$here/$name.c" -L"$out" -lxnu_m2v_remote -Wl,-rpath,'$ORIGIN' -o "$out/$name-remote"
done
if [[ $# == 2 ]]; then
    lib=$(cd "$2" && pwd)
    test -f "$lib/libxnu_m2v.so"
    "$cc" "$out/server.o" -L"$lib" -lxnu_m2v -pthread -Wl,-rpath,"$lib" -o "$out/xm2v-server"
    "$cc" "${flags[@]}" "$here/bgra.c" -L"$lib" -lxnu_m2v -Wl,-rpath,"$lib" -o "$out/bgra-local"
fi
