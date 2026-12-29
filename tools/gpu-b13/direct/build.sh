#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
export PATH="${MESA_BUILD_PATH:-$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin}:$HOME/.cargo/bin"
src=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build.sh NEW_OUT [MESA_CACHE]}
# Mesa reads the release after the epoch in e.g. "Glslang Version: 11:16.7.0".
# Turnip also needs --no-link. Fail before extracting Mesa or compiling Rust.
if ! glslangValidator --no-link --version | awk -F: '
    /^Glslang Version:/ {split($NF, v, /[.]/); ok = v[1]+0 > 12 || (v[1]+0 == 12 && v[2]+0 >= 2)}
    END {exit !ok}'; then
    echo 'Turnip needs glslangValidator >= 12.2 with --no-link. Set MESA_BUILD_PATH to include a compatible version (tested 16.7.0).' >&2
    exit 2
fi
bash "$src/../../glmark-native/freedreno/build-mesa.sh" "$out" "${2:-$out/download}" --prepare-only
if [[ ${YUDI_TU_SERVER:-0} == 1 ]]; then
    bash "$src/server.sh" "$out/wire" --arm64
else
    bash "$src/wire.sh" "$out/wire" --arm64
fi
bash "$src/air.sh" "$out/air" "${AIR_CACHE:-${2:-$out/download}}" --arm64
cp "$out/air/libyudi_tu_air.a" "$out/wire/"
cd "$out"
V=mesa/src/freedreno/vulkan
patch --batch --forward --fuzz=0 -d mesa -p1 <"$src/turnip-vpc.patch"
python3 -B - "$V/meson.build" <<'PY'
from pathlib import Path
import sys
p=Path(sys.argv[1])
s, tail = p.read_text().split("if with_symbols_check\n")
if "freedreno_icd" not in tail:
    raise ValueError("Expected Turnip ICD packaging suffix")
def change(old,new):
    global s
    if s.count(old)!=1:
        raise ValueError('Unexpected pinned Turnip build layout: ' + old)
    s=s.replace(old,new)
change("libvulkan_freedreno = shared_library(\n  'vulkan_freedreno',",
       "executable(\n  'yudi-tu-pass', 'xr_pass.cc',")
change("link_args : [vulkan_icd_link_args, ld_args_bsymbolic, ld_args_gc_sections, ld_args_build_id],",
       "link_args : [ld_args_gc_sections, ld_args_build_id, meson.project_build_root() / '../wire/libfixture.a', meson.project_build_root() / '../wire/libyudi_tu_air.a'],")
change("  link_depends : vulkan_icd_link_depends,\n  install : true,\n)\n\n",
       "  link_depends : [meson.project_build_root() / '../wire/libfixture.a', meson.project_build_root() / '../wire/libyudi_tu_air.a'],\n  install : false,\n)\n\n")
p.write_text(s)
PY
cp "$src/xr_pass.cc" "$src/air.h" "$V/"
if [[ ${YUDI_TU_SERVER:-0} == 1 ]]; then
    cp "$src/server-pass.inc" wire/xnu_m2v.h "$V/"
    sed -i '1i#define YUDI_TU_SERVER 1' "$V/xr_pass.cc"
fi
for stage in vert frag; do
    glslangValidator -V "$src/triangles.$stage" --vn "$stage" -o "$V/$stage.h"
done
export SOURCE_DATE_EPOCH=1797130890
meson setup build mesa --cross-file cross.ini --prefix=/usr --libdir=lib/aarch64-linux-gnu \
  --wrap-mode=nofallback --buildtype=release -Doptimization=2 -Db_ndebug=true \
  -Dplatforms=[] -Dgallium-drivers=[] -Dfreedreno-kmds=kgsl -Dvulkan-drivers=freedreno \
  -Dllvm=disabled -Degl=disabled -Dgbm=disabled -Dgles1=disabled -Dgles2=disabled \
  -Dglx=disabled -Dopengl=false -Dglvnd=disabled -Dgallium-va=disabled -Dvideo-codecs=[] \
  -Dbuild-tests=false -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled -Dxmlconfig=disabled
ninja -C build -j"${JOBS:-6}" src/freedreno/vulkan/yudi-tu-pass
elf=build/src/freedreno/vulkan/yudi-tu-pass
if [[ ${YUDI_TU_SERVER:-0} == 1 ]]; then
    python3 -B "$src/check-elf.py" "$elf" --server
    cp "$elf" yudi-tu-server
    python3 -B "$src/check-air-link.py" --kgsl .
else
    python3 -B "$src/check-elf.py" "$elf"
fi
