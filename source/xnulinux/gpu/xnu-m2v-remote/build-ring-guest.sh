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
# Use one set of client objects for the development dylib and the two
# self-contained tools. Only the development probes load a private dylib.
mkdir -p "$out/objects" "$out/cli"
for src in client xnu-view surface release; do
    "${cc[@]}" -c "$here/$src.c" -o "$out/objects/$src.o"
done
client=("$out/objects/client.o" "$out/objects/xnu-view.o" -framework IOKit)
lib=libxnu_m2v_remote.dylib
"${cc[@]}" -dynamiclib "${client[@]}" -install_name "@loader_path/$lib" -o "$out/$lib"
xcrun lipo "$out/$lib" -verify_arch arm64e
for probe in surface release; do
    "${cc[@]}" "$out/objects/$probe.o" "$out/$lib" -o "$out/$probe-remote"
    "${cc[@]}" "$out/objects/$probe.o" "${client[@]}" -o "$out/cli/$probe-remote"
    xcrun lipo "$out/$probe-remote" -verify_arch arm64e
    xcrun lipo "$out/cli/$probe-remote" -verify_arch arm64e
    xcrun otool -L "$out/cli/$probe-remote" | awk '
        NR > 1 && $1 !~ /^\/(usr\/lib|System\/Library)\// {
            print "Unexpected CLI dependency: " $1 > "/dev/stderr"
            exit 1
        }
        END { if (NR < 2) exit 1 }'
done
(cd "$out" && shasum -a 256 "$lib" surface-remote release-remote > SHA256SUMS)
(cd "$out/cli" && shasum -a 256 surface-remote release-remote > SHA256SUMS)
