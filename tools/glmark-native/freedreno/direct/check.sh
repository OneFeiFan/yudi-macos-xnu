#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
cd "$(dirname "$0")"
r=../../../../source/xnulinux/gpu/xnu-m2v-remote
i="$r/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/model" "$tmp/image.o" "$tmp/target.o"; rmdir "$tmp"' EXIT
cc -std=gnu11 -Wall -Werror -O2 -ffunction-sections -fdata-sections -Wl,--gc-sections -pthread \
   -DXR_RING -DXR_XNU_MAP -DXR_MAP_TEST -DXR_TEST_HOST -I"$r" -I"$i" \
   model.c "$r/xnu-map.c" "$r/test-xnu.c" -o "$tmp/model"
XR_TEST_SCATTER=1 "$tmp/model"
aarch64-linux-gnu-gcc -O2 -Wall -Werror -idirafter /usr/include -c target.c -o "$tmp/target.o"
if [[ -n "${SDK:-}" ]]; then
  clang-21 -target arm64-apple-macos14 -isysroot "$SDK" -O2 -Wall -Werror -fobjc-arc \
    -c image.m -o "$tmp/image.o"
fi
file "$tmp"/*.o
