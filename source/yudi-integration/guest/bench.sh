#!/bin/sh
# SPDX-License-Identifier: MIT
# bench.sh - GPU benchmark inside the xnulinux macOS guest (run over HTTP)
echo BENCH_START
export VT_ICD=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks/libvulkan_virtio.dylib
cd /var/tmp/p2 2>/dev/null || cd /System/Volumes/Data/var/tmp/p2 || exit 1
echo "pwd=$(pwd)"
echo "== machine =="
uname -a
echo "hw.memsize=$(sysctl -n hw.memsize)"
echo "hw.ncpu=$(sysctl -n hw.ncpu)"
echo "uptime: $(uptime)"
echo "== windowserver =="
ps ax -o pid,etime,command | grep -i '[W]indowServer' | head -2
echo "== vulkan device =="
./venus-compute compute.spv 2>&1 | head -3
echo "== compute x5 =="
i=1
sum=0
while [ $i -le 5 ]; do
  out=$(./venus-compute compute.spv 2>&1)
  echo "run$i: $(echo "$out" | grep -E 'compute .* ms|device=' | tr '\n' ' ')"
  i=$((i+1))
done
echo "== memory =="
vm_stat | head -5
echo BENCH_DONE
