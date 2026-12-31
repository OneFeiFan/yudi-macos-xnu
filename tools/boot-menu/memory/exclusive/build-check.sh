#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
here=$(dirname "$(realpath -e "$0")")
root=$(realpath -e "$here/../../../..")
k=$(realpath -e "$1")
out=$(realpath -m "$2")
[[ ! -e $out && $out == "$root"/out/* ]]
mkdir -m700 "$out"
cd "$out"
size=$(cat "$k/exclusive-mib")
[[ "$size" =~ ^[0-9]+$ && $size -gt 0 ]]
cp "$here/claim.h" "$here/check.c" "$here/rdinit.S" "$root/source/xnulinux/xnu-ko/fki_extents.h" .
if [[ $size == 12608 ]]; then cp "$here/compact.h" claim.h; fi
printf 'obj-m += check.o\nccflags-y += -std=gnu11 -DTEST_MIB=%s -Wno-declaration-after-statement\n' "$size" > Makefile
PATH=/usr/lib/llvm-14/bin:$PATH make -C "$k/out/common" M="$out" ARCH=arm64 LLVM=1 LLVM_IAS=1 CC=clang AS=clang CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- modules
aarch64-linux-gnu-strip --strip-debug check.ko
aarch64-linux-gnu-gcc -nostdlib -static -Wl,-z,max-page-size=4096,-s -o foxcheck rdinit.S
if [[ $size == 12608 ]]; then
    mkdir -p lib/firmware
    printf 'FOX-KC-PROBE' >lib/firmware/fox-test.bin
    printf 'foxcheck\nlib\nlib/firmware\nlib/firmware/fox-test.bin\n'
else
    printf 'foxcheck\n'
fi | cpio -o -H newc > check.cpio
test "$(stat -c %s check.cpio)" -le 65536
