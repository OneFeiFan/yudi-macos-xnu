#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Reuse the pinned benchmark's objects and data. Only the platform differs.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
out=$(realpath "${1:?output directory of build-glmark2.sh}")
: "${SDK:?macOS SDK required}"
cxx=${MAC_CXX:-clang++-21}
cd "$out/upstream/src"
test -s "$out/obj/main.cpp.o"
grep -Fq 'canvas.offscreen(Options::offscreen);' main.cpp
sed 's/canvas.offscreen(Options::offscreen);/canvas.offscreen(true);/' main.cpp >"$out/window-main.cpp"
common=(-target arm64-apple-macos14 -isysroot "$SDK" -O2 -std=c++17 -fvisibility=hidden)
"$cxx" "${common[@]}" -I. -Iglad/include -Ilibmatrix -Iscene-ideas -Iscene-terrain -Ilibpng -Ilibjpeg-turbo -I"$dir" \
    -DGLMARK2_USE_CGL=1 -DGLMARK2_USE_GL=1 -DGLMARK2_CGL_WINDOW=1 -DUSE_EXCEPTIONS -DGL_SILENCE_DEPRECATION \
    '-DGLMARK_VERSION="2023.01"' '-DGLMARK_DATA_PATH="data"' '-DGLMARK2_EXECUTABLE="glmark2-window"' \
    -c "$out/window-main.cpp" -o "$out/window-main.o"
"$cxx" "${common[@]}" -fobjc-arc -c "$dir/cgl-window.mm" -o "$out/cgl-window.o"
objs=()
for obj in "$out"/obj/*.o; do
    [[ "$obj" == "$out/obj/main.cpp.o" ]] || objs+=("$obj")
done
"$cxx" "${common[@]}" -fuse-ld=lld -Wl,-dead_strip "${objs[@]}" "$out/window-main.o" "$out/cgl-window.o" \
    -framework AppKit -framework Foundation -framework CoreFoundation -framework CoreGraphics -framework OpenGL \
    -lobjc -lz -o "$out/glmark2-window"
sha256sum "$out/glmark2-window"
