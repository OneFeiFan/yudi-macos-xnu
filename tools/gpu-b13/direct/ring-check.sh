#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build only. This test never goes into an installation bundle.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tu=$(realpath "${1:?usage: ring-check.sh ARM_SERVER_OUT MATCHED_HOST_OUT NEW_OUT}")
host=$(realpath "${2:?B13 host candidate}")
out=$(realpath -m "${3:?new test directory}")
b="$tu/wire/paired/source/xnulinux/gpu/xnu-m2v-remote"
grep -q 'define XR_VERSION YUDI_TU_VERSION' "$b/proto.h"
mkdir "$out"
aarch64-linux-gnu-gcc -std=gnu11 -O2 -Wall -Werror -Wno-unused-function -pthread -DXR_RING \
    -fmacro-prefix-map="$here"=tools/gpu-b13/direct -fmacro-prefix-map="$tu"=tu-build \
    -DXR_XNU_MAP -DYUDI_RING_CHECK -I"$tu/wire" -I"$b" \
    "$b/client.c" "$here/ring-check.c" "$here/server-test.c" -o "$out/check"
cp "$host/xm2v-hostcall" "$tu/yudi-tu-server" "$tu/air/red.air" "$out/"
(cd "$out"; sha256sum check xm2v-hostcall yudi-tu-server red.air >SHA256SUMS)
