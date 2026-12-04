#!/bin/bash
# SPDX-License-Identifier: MIT
cd /path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2 || exit 1
python3 -I fdt_patch.py vendor_boot_a.img --write vendor_boot_p3.img 2>&1 | tail -2
python3 -I fdt_patch.py vendor_boot_p3.img 2>&1 | grep -oE 'node=[a-z_]+ +size=0x[0-9a-f]+' | sort | uniq -c
sha256sum vendor_boot_p3.img
