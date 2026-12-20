#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
out=$(realpath "${1:?output directory}")
: "${SDK:?macOS SDK required}"
common=(-target arm64-apple-macos14 -isysroot "$SDK" -O2 -DFDGL_VISUAL)
"${MAC_CC:-clang-21}" "${common[@]}" -DFDGL_LEGACY -std=gnu11 -c "$dir/cgl.c" -o "$out/visual.o"
"${MAC_CXX:-clang++-21}" "${common[@]}" -std=c++17 -fobjc-arc -fuse-ld=lld -Wl,-dead_strip \
    "$dir/cgl-window.mm" "$out/visual.o" -framework AppKit -framework Foundation -framework CoreFoundation \
    -framework CoreGraphics -framework OpenGL -lobjc -o "$out/cgl-visual"
sha256sum "$out/cgl-visual"
