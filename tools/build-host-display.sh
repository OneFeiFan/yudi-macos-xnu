#!/usr/bin/env bash
# Native arm64 Linux build. Both input checkouts can also be bare repositories.
set -euo pipefail
if [[ $# -ne 3 ]]; then
    echo "Usage: $0 ANLAND_GIT VIRGL_GIT OUTPUT" >&2
    exit 2
fi
case "${YUDI_REC_PEN-0}" in
    0) pen_flags=() ;;
    1) pen_flags=(-DYUDI_REC_PEN=1) ;;
    *) echo "YUDI_REC_PEN must be 0 or 1" >&2; exit 2 ;;
esac
root=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$3"
out=$(realpath "$3")
work=$(mktemp -d "$out/build-host.XXXXXXXX")
mkdir "$work/anland" "$work/virgl"
git -C "$1" archive c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d | tar -xC "$work/anland"
if [[ ${YUDI_GRAPHICS:-legacy} != b13 ]]; then
git -C "$2" archive 24ce0a629971fd8cb71a8bdb6aa8a4f11b5239de | tar -xC "$work/virgl"
cd "$work/virgl"
patch -p1 < "$root/tools/virgl-kgsl-meson.patch"
host="$root/source/graphics/host"
cp "$host/kgsl_renderer.c" src/drm/kgsl/
cp "$host/kgsl/"*.h src/drm/kgsl/
meson setup "$work/renderer" . -Ddrm-kgsl=true -Dvenus-experimental=true -Dplatforms=egl --buildtype=release
ninja -C "$work/renderer" src/libvirglrenderer.so.1.7.7
fi
cmake -S "$work/anland/libdisplay_producer" -B "$work/producer"
cmake --build "$work/producer" --parallel 4
bridge="$root/source/graphics/display-bridge"
# Keep the daemon-only diagnostic pattern generator out of display-bridge.
cc "${pen_flags[@]}" -O2 -pthread -ffunction-sections -Wl,--gc-sections -I"$bridge" -I"$work/anland/libdisplay_producer" -I"$work/anland/common" \
    "$bridge/mac-anland-fixed-shared.c" "$bridge/display_gpu.c" -L"$work/producer" \
    -ldisplay_producer -lvulkan -lm -o "$work/display-bridge"
# The legacy CSV upload column is zero by construction. Fail packaging if
# framebuffer readback or CPU staging ever returns to the desktop executable.
symbols=$(nm -D --undefined-only "$work/display-bridge")
if grep -Eq ' U (pread(64)?|vkMapMemory|vkCmdCopyBufferToImage)(@|$)' <<<"$symbols"; then
    echo "Unexpected CPU frame path in display-bridge" >&2
    exit 1
fi
if [[ ${YUDI_GRAPHICS:-legacy} = b13 ]]; then
    install -m755 "$work/display-bridge" "$work/producer/libdisplay_producer.so" "$out/"
    exit 0
fi
# Use the virtgpu UAPI shipped with this renderer. Distro libdrm may predate context-init.
mkdir -p "$work/include/virgl" "$work/include/drm"
cp src/virglrenderer.h "$work/include/virgl/"
cp src/drm/drm-uapi/{drm.h,drm_mode.h,virtgpu_drm.h} "$work/include/drm/"
cc -O2 -pthread -I"$work/include" -I"$(pkg-config --variable=includedir libdrm)/libdrm" \
    -I"$host" -I"$bridge" "$host/vgpu_daemon.c" "$bridge/display_gpu.c" \
    -L"$work/renderer/src" -lvirglrenderer -lvulkan -o "$work/vgpu-daemon-m2v-fence"
install -m755 "$work/vgpu-daemon-m2v-fence" "$out/"
install -m755 "$work/display-bridge" "$work/producer/libdisplay_producer.so" "$out/"
install -m755 "$work/renderer/src/libvirglrenderer.so.1.7.7" "$out/libvirglrenderer.so.1"
