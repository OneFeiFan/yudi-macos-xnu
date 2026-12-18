#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Standalone Darwin probes only. This never modifies the Metal bundle or a disk.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build-ring-guest.sh OUTPUT}
inc="$here/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
sdk=$(xcrun --sdk macosx --show-sdk-path)
mkdir -p "$out"
out=$(cd "$out" && pwd)
python3 "$here/gen.py" "$inc/xnu_m2v.h" "$out"

cc=(xcrun --sdk macosx clang -arch arm64e -isysroot "$sdk" -mmacosx-version-min=14.0
    -std=gnu11 -O2 -Wall -Werror=implicit-function-declaration -Wno-unused-function
    -DXR_RING -DXR_XNU_MAP -I"$out" -I"$inc")
lib=libxnu_m2v_remote.dylib
"${cc[@]}" -dynamiclib "$here/client.c" "$here/xnu-view.c" -framework IOKit \
    -install_name "@loader_path/$lib" -o "$out/$lib"
xcrun lipo "$out/$lib" -verify_arch arm64e
for probe in surface release; do
    "${cc[@]}" "$here/$probe.c" "$out/$lib" -o "$out/$probe-remote"
    xcrun lipo "$out/$probe-remote" -verify_arch arm64e
done
(cd "$out" && shasum -a 256 "$lib" surface-remote release-remote > SHA256SUMS)
