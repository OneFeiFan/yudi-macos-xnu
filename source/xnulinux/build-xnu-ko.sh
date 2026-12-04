#!/bin/bash
set -e
export PATH=/usr/lib/llvm-14/bin:$PATH
OUT=/path/to/yudi-workspace/projects/yudi-gki/kernel-sources/out-fki-carve/common
SRC=/path/to/yudi-workspace/projects/yudi-gki/kernel-sources/fki-root/common
M=/path/to/yudi-workspace/projects/yudi-gki/kernel-sources/work/active/xnulinux-06bc271/xnu-ko
COMMON_ARGS="ARCH=arm64 LLVM=1 LLVM_IAS=1 CC=clang AS=clang CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu- GCC_TOOLCHAIN=/ KCFLAGS=-Wno-unused-but-set-variable -j16 modules"
if [ -f "$OUT/Makefile" ]; then
  echo "build: -C OUT"
  make -C "$OUT" M="$M" $COMMON_ARGS 2>&1 | tail -12
else
  echo "build: -C SRC O=OUT"
  make -C "$SRC" O="$OUT" M="$M" $COMMON_ARGS 2>&1 | tail -12
fi
ls -l "$M/xnu.ko"
