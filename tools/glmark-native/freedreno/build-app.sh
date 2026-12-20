#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build an app bundle for a test Mac from the pinned upstream build.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
out=$(realpath "${1:?directory produced by build-glmark2.sh}")
: "${SDK:?macOS SDK required}"
cxx=${MAC_CXX:-clang++-21}
cd "$out/upstream/src"
test -f "$out/obj/main.cpp.o"
test -f "$out/data.sha256"
test "$(grep -c 'benchmarks.push_back(' default-benchmarks.h)" -eq 33
common=(-target arm64-apple-macos14 -isysroot "$SDK" -O2 -std=c++17 -fvisibility=hidden -DGLMARK2_CGL_APP=1)
sed -e 's/canvas.offscreen(Options::offscreen);/canvas.offscreen(true);/' \
    -e 's/^main(int argc, char \*argv\[\])/glmark2Main(int argc, char *argv[])/' main.cpp >"$out/app-core.cpp"
grep -q 'glmark2Main(int' "$out/app-core.cpp"
grep -q 'canvas.offscreen(true)' "$out/app-core.cpp"
"$cxx" "${common[@]}" -I. -Iglad/include -Ilibmatrix -Iscene-ideas -Iscene-terrain -Ilibpng -Ilibjpeg-turbo -I"$dir" \
    -DGLMARK2_USE_CGL=1 -DGLMARK2_USE_GL=1 -DGLMARK2_CGL_WINDOW=1 -DUSE_EXCEPTIONS -DGL_SILENCE_DEPRECATION \
    '-DGLMARK_VERSION="2023.01"' '-DGLMARK_DATA_PATH="data"' '-DGLMARK2_EXECUTABLE="glmark2-window"' \
    -c "$out/app-core.cpp" -o "$out/app-core.o"
for f in glmark-app cgl-window;do
    "$cxx" "${common[@]}" -I. -fobjc-arc -c "$dir/$f.mm" -o "$out/app-$f.o"
done
objs=()
for obj in "$out"/obj/*.o; do
    [[ "$obj" == "$out/obj/main.cpp.o" ]] || objs+=("$obj")
done
app="$out/glmark2.app/Contents"
test ! -e "$out/glmark2.app"
mkdir -p "$app/MacOS" "$app/Resources"
cp -R ../data ../COPYING ../COPYING.SGI "$out/data.sha256" "$app/Resources/"
(cd "$app/Resources" && sha256sum -c --quiet data.sha256)
python3 -B - "$app/Info.plist" <<'PY'
import plistlib,sys
with open(sys.argv[1],"xb") as f:
    plistlib.dump(dict(CFBundleExecutable="glmark2",CFBundleName="glmark2",
        CFBundleIdentifier="org.yudi.glmark2.preview",CFBundlePackageType="APPL",
        CFBundleVersion="1",CFBundleShortVersionString="2023.01",
        LSMinimumSystemVersion="14.0",NSHighResolutionCapable=True),f)
PY
"$cxx" "${common[@]}" -fuse-ld=lld -Wl,-dead_strip "${objs[@]}" "$out/app-core.o" \
    "$out/app-glmark-app.o" "$out/app-cgl-window.o" -framework AppKit -framework Foundation \
    -framework CoreFoundation -framework CoreGraphics -framework OpenGL -lobjc -lz -o "$app/MacOS/glmark2"
cd "$out"
tar --format=ustar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --mode='u=rwX,go=rX' -cf - glmark2.app | gzip -n >glmark2-app.tar.gz
sha256sum glmark2.app/Contents/MacOS/glmark2 glmark2-app.tar.gz
