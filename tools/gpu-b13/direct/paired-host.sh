#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Opt-in only. Nothing is installed. The stock kit remains the default.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:?usage: paired-host.sh NEW_OUT B13_LIB_DIR}")
lib=$(realpath "${2:?matching B13 lib directory}")
test -s "$lib/libxnu_m2v.so"
mkdir "$out"
python3 -B "$here/../prepare.py" --fki-loans "$out/paired"
b="$out/paired/source/xnulinux/gpu/xnu-m2v-remote"
inc="$b/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
python3 -B "$b/gen.py" "$inc/xnu_m2v.h" "$out" > "$out/gen.log"
python3 -B "$here/server-profile.py" "$b" "$out" --paired-worker
aarch64-linux-gnu-gcc -O2 -std=gnu11 -DXR_RING -DXR_XNU_MAP -Werror -Wall -Wno-unused-function \
    -I"$out" -I"$b" -I"$inc" -I"$here" -pthread \
    "$out/hostcall.c" "$b/server.c" "$b/xnu-map.c" \
    -L"$lib" -Wl,-z,defs -Wl,-rpath,'$ORIGIN' -lxnu_m2v -o "$out/xm2v-hostcall"
sha256sum "$out/xm2v-hostcall" "$lib/libxnu_m2v.so"
