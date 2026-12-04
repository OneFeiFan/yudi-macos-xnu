#!/bin/bash
# SPDX-License-Identifier: MIT
cd /path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2 || exit 1
for s in 'mem=10G' 'fki.carve_base=0xA65400000' 'fki.carve_mb=4096' 'stack_depot_disable' 'androidboot'; do
  printf '%s -> ' "$s"
  grep -abo -- "$s" boot_a.img | head -3 | tr '\n' ' '
  echo
done
echo ---CMDLINE_HEAD---
grep -abo 'stack_depot_disable' boot_a.img | head -1
