#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
src = "/path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2/boot_a.img"
dst = "/path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2/boot_8g_a.img"

data = bytearray(open(src, "rb").read())
assert data[:8] == b"ANDROID!"
off = 44
old = b"mem=10G fki.carve_base=0xA65400000 fki.carve_mb=4096"
new = b"mem=8G fki.carve_base=0x9A0000000 fki.carve_mb=6400"
cur = bytes(data[off:off + len(old)])
print("old:", cur, len(cur))
assert cur == old, "cmdline mismatch"
assert len(new) <= len(old), (len(new), len(old))
field = bytearray(data[off:off + len(old)])
field[:len(new)] = new
for i in range(len(new), len(field)):
    field[i] = 0
data[off:off + len(old)] = field
open(dst, "wb").write(data)
print("new:", new, len(new))
d2 = open(dst, "rb").read()
print("verify:", d2[off:off + len(old)])
