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
case "${YUDI_FKI_EXTENTS:-0}" in
    0) ;;
    1)
        test "${YUDI_GRAPHICS:-legacy}" = b13 || { echo "Split RAM requires B13" >&2; exit 2; }
        patch -s --batch --forward --fuzz=0 -d "$writer" -p1 < "$root/source/xnulinux/fki-memory/xnu-ko.patch"
        ;;
    *) echo "Unknown YUDI_FKI_EXTENTS option" >&2; exit 2 ;;
esac
case "${YUDI_FKI_LOANS:-0}" in
    0) ;;
    1)
        [[ ${YUDI_FKI_EXTENTS:-0} == 1 ]] || { echo "Loans require split memory" >&2; exit 2; }
        loan="$root/source/xnulinux/fki-memory"
        patch -s --batch --forward --fuzz=0 -d "$dma" -p1 < "$loan/dma-loan.patch"
        patch -s --batch --forward --fuzz=0 -d "$writer" -p1 < "$loan/host-service.patch"
        cp "$loan"/{loan,host-loan,host-exchange,host-service}.h "$writer/"
        ;;
    *) echo "Unknown YUDI_FKI_LOANS option" >&2; exit 2 ;;
esac
case "${YUDI_REC_SCAN:-0}" in
    0) ;;
    1)
        [[ ${YUDI_FKI_LOANS:-0} == 1 ]] || { echo "REC scan requires the paired loans profile" >&2; exit 2; }
        wifi="$root/tools/boot-menu/wifi"
        patch -s --batch --forward --fuzz=0 -d "$writer" -p1 < "$wifi/scan-host.patch"
        cp "$wifi"/scan-{abi,slot,host}.h "$writer/"
        ;;
    *) echo "Unknown YUDI_REC_SCAN option" >&2; exit 2 ;;
esac
PATH="$ACK_BIN:$PATH" make "${args[@]}" M="$dma" "${dma_args[@]}" modules
PATH="$ACK_BIN:$PATH" make "${args[@]}" M="$scanout" KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers" modules
PATH="$llvm14:$PATH" make "${args[@]}" M="$writer" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
    KCFLAGS=-Wno-unused-but-set-variable KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers $scanout/Module.symvers" modules
cp "$dma/yudi_dma16.ko" "$scanout/yudi_scanout.ko" "$writer/xnu.ko" "$output/"
(cd "$output" && sha256sum yudi_dma16.ko yudi_scanout.ko xnu.ko)
