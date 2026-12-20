#!/usr/bin/env bash
# Build the three external modules against a configured yudi FKI kernel.
set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: ACK_BIN=/path/to/clang/bin LLVM14_BIN=/usr/lib/llvm-14/bin $0 KERNEL_OUT OUTPUT" >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
kernel=$(realpath "$1")
test -s "$kernel/Module.symvers" || { echo "Missing kernel Module.symvers" >&2; exit 1; }
: "${ACK_BIN:?Set ACK_BIN to the Android kernel compiler bin directory}"
llvm14=${LLVM14_BIN:-/usr/lib/llvm-14/bin}
mkdir -p "$2"
output=$(realpath "$2")
stage=$(mktemp -d "$output/build.XXXXXXXX")
mkdir -p "$stage/graphics" "$stage/xnulinux/xnu-patches"
cp -R "$root/source/graphics/"{host,scanout-provider} "$stage/graphics/"
cp -R "$root/source/xnulinux/"{xnu-ko,iosurface_import.h,shared_scanout.h} "$stage/xnulinux/"
cp -R "$root/source/xnulinux/xnu-patches/include" "$stage/xnulinux/xnu-patches/"
args=(-C "$kernel" ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu-)
dma="$stage/graphics/host"
scanout="$stage/graphics/scanout-provider/yudi-scanout"
writer="$stage/xnulinux/xnu-ko"
case "${YUDI_GRAPHICS:-legacy}" in
    legacy) dma_args=() ;;
    b13) dma_args=(KCFLAGS=-DYUDI_SCANOUT_ONLY=1) ;;
    *) echo "Unknown graphics profile" >&2; exit 2 ;;
esac
PATH="$ACK_BIN:$PATH" make "${args[@]}" M="$dma" "${dma_args[@]}" modules
PATH="$ACK_BIN:$PATH" make "${args[@]}" M="$scanout" KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers" modules
PATH="$llvm14:$PATH" make "${args[@]}" M="$writer" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
    KCFLAGS=-Wno-unused-but-set-variable KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers $scanout/Module.symvers" modules
cp "$dma/yudi_dma16.ko" "$scanout/yudi_scanout.ko" "$writer/xnu.ko" "$output/"
(cd "$output" && sha256sum yudi_dma16.ko yudi_scanout.ko xnu.ko)
