#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import sys

src = "/path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2/boot_a.img"
dst = "/path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2/boot_6g_a.img"

data = bytearray(open(src, "rb").read())
assert data[:8] == b"ANDROID!", "not a boot image"

off = 44
old = b"mem=10G fki.carve_base=0xA65400000 fki.carve_mb=4096"
new = b"mem=10G fki.carve_base=0xA65400000 fki.carve_mb=6400"
assert len(old) == len(new)
cur = bytes(data[off:off + len(old)])
print("current cmdline:", cur)
assert cur == old, "cmdline mismatch"
data[off:off + len(new)] = new
open(dst, "wb").write(data)
print("wrote", dst)

# verify
d2 = open(dst, "rb").read()
print("patched cmdline:", d2[off:off + len(new)])
