#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Compile only the two optional endpoints. Nothing is installed or linked into a KC.
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ $# == 4 && ( $1 == guest || $1 == host ) ]] || {
    echo 'usage: build-office.sh guest XNU_TREE NET_HEADERS NEW_DIR | host KERNEL_OUT MODULE_BUILD NEW_DIR' >&2
    exit 2
}
a=$(realpath -e "$2")
b=$(realpath -e "$3")
mkdir "$4"
out=$(realpath -e "$4")
stage=$(mktemp -d "$out/build.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
export TMPDIR="$stage"
x=source/xnulinux
office=tools/boot-menu/storage
apply() { patch -s --forward --batch --fuzz=0 --no-backup-if-mismatch -d "$1" -p1 <"$2"; }
if [[ $1 == guest ]]; then
    cp -R "$x/kexts/XnuInput" "$stage/driver"
    cp "$office"/office-{abi,guest}.h "$stage/driver"
    apply "$stage/driver" "$office/office-guest.patch"
    nice -n 15 python3 -B - "$a" "$b" "$stage" <<'PY'
from pathlib import Path
import runpy
import subprocess
import sys
tree, net, stage = map(Path, sys.argv[1:])
abi = runpy.run_path("tools/boot-menu/wifi/controller-abi.py")
local = abi["sdk"](tree, net, stage)
inc = stage / "include"
sdk = tree / "toolchains/sdks/MacOSX26.1.sdk"
headers = sdk / "System/Library/Frameworks/Kernel.framework/Headers"
for name in ("hid", "hidsystem", "hidevent", "graphics", "storage"):
    (inc / "IOKit" / name).symlink_to(headers / "IOKit" / name)
(inc / "HIDDriverKit").symlink_to(headers / "HIDDriverKit")
(inc / "TargetConditionals.h").symlink_to(sdk / "usr/include/TargetConditionals.h")
subprocess.run([sys.executable, "-B", local, "XnuInput", stage / "driver/XnuInput.cpp",
                "-I", inc, "-I", Path("source/xnulinux/kexts/include").resolve(),
                "-D", "YUDI_REC_PEN=1", "--obj", "k27-obj"], cwd=stage, check=True)
PY
    target="$out/XnuInput.o"
    cp "$stage/out/x12377/native-kexts/XnuInput/XnuInput.o" "$target"
    file "$target" | grep 'Mach-O.*arm64e'
    grep -aq YudiOfficeStatus "$target"
    sha256sum "$x"/kexts/XnuInput/* "$office"/office-{abi.h,guest.h,guest.patch} >"$out/inputs.sha256"
else
    # Same split-RAM, loans and REC scan profile as tools/build-kmods.sh.
    dma="$b/graphics/host/Module.symvers"
    scan="$b/graphics/scanout-provider/yudi-scanout/Module.symvers"
    test -s "$a/Module.symvers" && test -s "$dma" && test -s "$scan" || exit 2
    mkdir -p "$stage/xnulinux/xnu-patches"
    cp -R "$x"/{xnu-ko,iosurface_import.h,shared_scanout.h} "$stage/xnulinux/"
    cp -R "$x/xnu-patches/include" "$stage/xnulinux/xnu-patches/"
    writer="$stage/xnulinux/xnu-ko"
    loan="$x/fki-memory"
    wifi=tools/boot-menu/wifi
    apply "$writer" "$loan/xnu-ko.patch"
    apply "$writer" "$loan/host-service.patch"
    cp "$loan"/{loan,host-loan,host-exchange,host-service}.h "$writer/"
    apply "$writer" "$wifi/scan-host.patch"
    cp "$wifi"/scan-{abi,slot,host}.h "$writer/"
    apply "$writer" "$office/office-host.patch"
    cp "$office/office-abi.h" "$writer/"
    PATH="${LLVM14_BIN:-/usr/lib/llvm-14/bin}:$PATH" nice -n 15 make -j1 -C "$a" ARCH=arm64 \
        LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- \
        M="$writer" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
        KCFLAGS=-Wno-unused-but-set-variable KBUILD_EXTRA_SYMBOLS="$dma $scan" modules
    target="$out/xnu.ko"
    cp "$writer/xnu.ko" "$target"
    file "$target" | grep 'ARM aarch64'
    grep -aq rec_office "$target"
    sha256sum "$x"/xnu-ko/* "$x"/{iosurface_import.h,shared_scanout.h} "$x"/xnu-patches/include/* \
        "$office"/office-{abi.h,host.patch} "$loan"/{xnu-ko,host-service}.patch \
        "$loan"/{loan,host-loan,host-exchange,host-service}.h "$wifi"/scan-{abi,slot,host}.h \
        "$wifi/scan-host.patch" "$a/Module.symvers" "$dma" "$scan" >"$out/inputs.sha256"
fi
sha256sum "$0" >>"$out/inputs.sha256"
sha256sum "$target" | tee "$out/output.sha256"
