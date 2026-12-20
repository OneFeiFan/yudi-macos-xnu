#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Linux cross-build of upstream 2023.01 with a native offscreen CGL platform.
set -euo pipefail
src=$(realpath "${1:?glmark2 2023.01 source archive}")
out=$(realpath -m "${2:?new build directory}")
dir=$(cd "$(dirname "$0")" && pwd)
: "${SDK:?macOS SDK required}"
echo "8fece3fc323b643644a525be163dc4931a4189971eda1de8ad4c1712c5db3d67  $src" |sha256sum -c -
mkdir "$out"
mkdir "$out/upstream" "$out/obj"
tar xf "$src" --strip-components=1 -C "$out/upstream"
patch --batch --fuzz=0 -d "$out/upstream" -p1 <"$dir/cgl-depth.patch"
cd "$out/upstream/src"
python3 -B - <<'PY'
import ast,pathlib
p=pathlib.Path('main.cpp')
s=p.read_text()
for a,b in [
 ('#if GLMARK2_USE_X11\n#include', '#if GLMARK2_USE_CGL\n#include "cgl-platform.h"\n#elif GLMARK2_USE_X11\n#include'),
 ('#if GLMARK2_USE_X11\n    NativeStateX11', '#if GLMARK2_USE_CGL\n    NativeStateCGL native_state;\n#elif GLMARK2_USE_X11\n    NativeStateX11'),
 ('#if GLMARK2_USE_EGL\n    GLStateEGL', '#if GLMARK2_USE_CGL\n    GLStateCGL gl_state;\n#elif GLMARK2_USE_EGL\n    GLStateEGL')]:
    assert s.count(a)==1
    s=s.replace(a,b)
p.write_text(s)
common=ast.literal_eval(pathlib.Path('meson.build').read_text().split('=',1)[1].split(']',1)[0]+']')
pathlib.Path('../../sources').write_text('\n'.join(common+['main.cpp'])+'\n')
PY
# Upstream bundles Android's generated jpeg config. Use its portable C routines.
sed -i 's/^#define WITH_SIMD 1$/\/\* WITH_SIMD disabled for portable jpeg \*\//' libjpeg-turbo/jconfig.h
sed -i 's/#      include <fp.h>/#      include <math.h>/' libpng/pngconf.h
export out SDK dir
export MAC_CC=${MAC_CC:-clang-21} MAC_CXX=${MAC_CXX:-clang++-21}
compile_glmark() {
    local src=$1
    local flags=(-target arm64-apple-macos14 -isysroot "$SDK" -O2 -fvisibility=hidden
        -I. -Iglad/include -Ilibmatrix -Iscene-ideas -Iscene-terrain -Ilibpng -Ilibjpeg-turbo -I"$dir"
        -DGLMARK2_USE_CGL=1 -DGLMARK2_USE_GL=1 -DUSE_EXCEPTIONS -DGL_SILENCE_DEPRECATION
        '-DGLMARK_VERSION="2023.01"' '-DGLMARK_DATA_PATH="data"' '-DGLMARK2_EXECUTABLE="glmark2"')
    local obj="$out/obj/${src//\//_}.o"
    if [[ "$src" == *.c ]]; then
        "$MAC_CC" "${flags[@]}" -std=gnu11 -c "$src" -o "$obj"
    else
        "$MAC_CXX" "${flags[@]}" -std=c++17 -c "$src" -o "$obj"
    fi
}
export -f compile_glmark
{ cat "$out/sources"; printf '%s\n' glad/src/gl.c libpng/*.c libjpeg-turbo/{jcomapi,jdapimin,jdapistd,jdatasrc,jdcoefct,jdcolor,jddctmgr,jdhuff,jdinput,jdmainct,jdmarker,jdmaster,jdmerge,jdphuff,jdpostct,jdsample,jdtrans,jerror,jidctflt,jidctfst,jidctint,jidctred,jmemmgr,jmemnobs,jquant1,jquant2,jsimd_none,jutils}.c; } |
    xargs -P "${JOBS:-4}" -n1 bash -c 'compile_glmark "$1"' _
"$MAC_CXX" -target arm64-apple-macos14 -isysroot "$SDK" -fuse-ld=lld -Wl,-dead_strip \
    "$out"/obj/*.o -framework OpenGL -lz -o "$out/glmark2"
cd "$out"
bash "$dir/package-glmark2.sh" "$out"
