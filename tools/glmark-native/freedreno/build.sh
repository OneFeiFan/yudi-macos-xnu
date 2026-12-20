#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Linux cross build. Inputs are read-only. Do not overwrite an existing kit.
set -euo pipefail
s=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$s/../../.." && pwd)
xr="$repo/source/xnulinux/gpu/xnu-m2v-remote"
inc="$xr/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
out=${1:?usage: build.sh OUTPUT_DIR TRIXIE_LIB_DIR MESA_STAGE B13_LIB_DIR}
sys=$(realpath "${2:?missing aarch64 GLVND link directory}")
(cd "$sys" && sha256sum -c "$s/link.sha256")
stage=$(realpath "${3:?missing pinned Mesa stage}")
: "${SDK:?set SDK to a macOS SDK}"
m2v=$(realpath "${4:?missing B13 host library directory}")
test -s "$m2v/libxnu_m2v.so"
test "$(cat "$stage/mesa.revision")" = c49a0725df902d3da44a3e31a6fdc9cfba74a66b || exit 2
(cd "$stage" && sha256sum -c mesa.sha256)
mkdir -p "$(dirname "$out")"
mkdir "$out"
out=$(realpath "$out")
tmp=$(mktemp -d "$out/work.XXXXXXXX")
trap 'if [[ "$tmp" == "$out"/work.???????? ]]; then rm -rf -- "$tmp"; fi' EXIT
kit="$out/model"
mkdir "$kit"
mkdir "$kit/lib"
python3 "$xr/gen.py" "$inc/xnu_m2v.h" "$tmp"
common=(-std=gnu11 -O2 -Wall -Werror -DXR_RING -DXR_XNU_MAP -I"$tmp" -I"$xr" -I"$inc")
"${BUILD_CC:-cc}" "${common[@]}" "$s/check-dispatch.c" "$s/worker.c" -o "$tmp/check-dispatch"
"$tmp/check-dispatch"
mac=("${MAC_CC:-clang-21}" -target arm64-apple-macos14 -isysroot "$SDK" -fuse-ld=lld)
"${mac[@]}" -O2 -Wall -Werror -fobjc-arc "$s/metal-info.m" -framework Metal -framework Foundation -o "$out/metal-info"
"${mac[@]}" -O2 -Wall -Werror "$s/cgl.c" -framework OpenGL -o "$out/cgl-probe"
"${mac[@]}" -DFDGL_LEGACY -O2 -Wall -Werror "$s/cgl.c" -framework OpenGL -o "$out/cgl-legacy"
"${mac[@]}" "${common[@]}" "$s/client.c" "$xr/xnu-view.c" -framework IOKit -framework CoreFoundation -o "$out/fd-client"
cc=${CC:-aarch64-linux-gnu-gcc}
cross=(-idirafter /usr/include -ffunction-sections -fdata-sections -Wl,--gc-sections -pthread)
link=(-L"$sys" -Wl,-rpath-link,"$sys" -l:libEGL.so.1 -l:libOpenGL.so.0 -l:libc.so.6 -l:ld-linux-aarch64.so.1)
"$cc" -O2 -Wall -Werror -idirafter /usr/include "$s/host.c" -o "$kit/gl-host" "${link[@]}"
# The optional GL branch lives in the existing per-owner worker. Only
# the model replaces the kernel transport. Do not deploy the model.
worker=(-Wno-unused-function -DXR_FDGL_PROBE "$xr/hostcall.c" "$xr/xnu-map.c" "$xr/server.c"
        "$s/worker.c" "$s/host.c" -L"$m2v" -lxnu_m2v -Wl,-z,defs)
"$cc" "${common[@]}" "${cross[@]}" "${worker[@]}" "${link[@]}" -o "$out/xm2v-hostcall-fdgl"
"$cc" "${common[@]}" "${cross[@]}" -DXR_MAP_TEST -DXR_TEST_HOST "$xr/test-xnu.c" \
    "${worker[@]}" "${link[@]}" -o "$kit/fd-worker-model"
"$cc" "${common[@]}" "${cross[@]}" -DXR_MAP_TEST \
    "$s/client.c" "$xr/xnu-view.c" "$xr/test-xnu.c" -o "$kit/fd-client-model"
d="$stage/usr/lib/aarch64-linux-gnu"
install -m 0644 "$stage/mesa.revision" "$kit/mesa.revision"
cp -L "$d/libgallium-27.0.0-devel.so" "$d/libgbm.so.1" "$d/libEGL_mesa.so.0" "$kit/lib/"
printf '%s\n' '{"file_format_version":"1.0.0","ICD":{"library_path":"libEGL_mesa.so.0"}}' >"$kit/vendor.json"
install -m 0755 "$s/run-model.sh" "$kit/run-model.sh"
(cd "$kit"; sha256sum run-model.sh gl-host fd-*-model lib/*.so* mesa.revision vendor.json >sha256)
(cd "$out"; sha256sum fd-client cgl-probe cgl-legacy metal-info xm2v-hostcall-fdgl model/sha256 >SHA256SUMS)
