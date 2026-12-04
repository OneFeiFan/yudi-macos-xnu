#!/bin/bash
cd /path/to/yudi-workspace/projects/yudi-gki/kernel-sources/work/active/xnulinux-06bc271 || exit 1
ls -l xnu-ko/.world.o.cmd* 2>&1
make -C /path/to/yudi-workspace/projects/yudi-gki/kernel-sources/out-fki-carve/common M="$PWD/xnu-ko" \
  ARCH=arm64 LLVM=1 CC=clang AS=clang CROSS_COMPILE=aarch64-linux-gnu- \
  CLANG_TRIPLE=aarch64-linux-gnu- GCC_TOOLCHAIN=/ \
  KCFLAGS=-Wno-unused-but-set-variable V=1 modules > /tmp/xnu-v1.log 2>&1
echo "make_rc=$?"
grep -n "world.S" /tmp/xnu-v1.log | head -3
grep -n -m2 "world.o" /tmp/xnu-v1.log | head -3
