#!/bin/bash
# SPDX-License-Identifier: MIT
cd /path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2 || exit 1
echo ===HEADER===
dd if=boot_a.img bs=1 skip=0 count=192 2>/dev/null | strings -n 4 | head -10
echo ===BUILTIN_CMDLINE===
dd if=boot_a.img bs=1 skip=32238685 count=2048 2>/dev/null | strings -n 8 | head -5
echo ===SECOND_AREA===
dd if=boot_a.img bs=1 skip=37796958 count=256 2>/dev/null | strings -n 8 | head -5
