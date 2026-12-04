#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Patch vendor_boot DTBs: grow CMA reserved-memory regions.

Usage: fdt_patch.py <vendor_boot.img> [--write out.img]
Reports every FDT found, the target nodes, and the size patches applied.
"""
import struct
import sys

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9

TARGETS = {
    "non_secure_display_region": 0x20000000,  # 512 MiB
    "user_contig_region": 0x04000000,         # 64 MiB
    "demura_heap_region": 0x10000000,         # 256 MiB (above 4 GiB)
}

def be32(b, o):
    return struct.unpack_from(">I", b, o)[0]

def fdt_ok(data, i):
    if i + 40 > len(data):
        return None
    total = be32(data, i + 4)
    if not (40 <= total <= len(data) - i) or total >= 64 << 20:
        return None
    off_struct = be32(data, i + 8)
    off_strings = be32(data, i + 12)
    if off_struct >= total or off_strings >= total:
        return None
    if be32(data, i + off_struct) != FDT_BEGIN_NODE:
        return None
    return total

def find_fdts(data):
    out, pos = [], 0
    while True:
        i = data.find(b"\xd0\x0d\xfe\xed", pos)
        if i < 0:
            break
        total = fdt_ok(data, i)
        if total:
            out.append((i, total))
            pos = i + total
        else:
            pos = i + 4
    return out

def walk(data, base, total):
    hdr = {}
    hdr["size_dt_struct"] = be32(data, base + 36)
    off_struct = be32(data, base + 8)
    off_strings = be32(data, base + 12)
    sstart = base + off_struct
    p = sstart
    end = p + hdr["size_dt_struct"]
    stack = []
    patches = []

    def align_rel(pos, a):
        return sstart + ((pos - sstart + a - 1) // a) * a

    while p + 4 <= end:
        tok = be32(data, p)
        p += 4
        if tok == FDT_BEGIN_NODE:
            e = data.index(b"\0", p)
            name = data[p:e].decode("latin1")
            p = align_rel(e + 1, 4)
            stack.append(name)
        elif tok == FDT_END_NODE:
            if stack:
                stack.pop()
        elif tok == FDT_PROP:
            ln = be32(data, p)
            no = be32(data, p + 4)
            p += 8
            e = data.index(b"\0", base + off_strings + no)
            pname = data[base + off_strings + no:e].decode("latin1")
            val = p
            if stack and stack[-1] in TARGETS and pname == "size":
                old = struct.unpack_from(">I", data, val + ln - 4)[0]
                new = TARGETS[stack[-1]]
                print("  node=%-26s size=0x%08x (%d MiB) -> 0x%08x (%d MiB) @%#x"
                      % (stack[-1], old, old >> 20, new, new >> 20, val + ln - 4))
                patches.append((val + ln - 4, new))
            p = align_rel(p + ln, 4)
        elif tok == FDT_END:
            break
        elif tok == FDT_NOP:
            pass
        else:
            print("  unknown token %#x at %#x" % (tok, p - 4))
            break
    return patches

def main():
    path = sys.argv[1]
    out = None
    if len(sys.argv) >= 4 and sys.argv[2] == "--write":
        out = sys.argv[3]
    data = bytearray(open(path, "rb").read())
    fdts = find_fdts(data)
    print("FDTs found: %d" % len(fdts))
    all_patches = []
    for i, (base, total) in enumerate(fdts):
        print("FDT %d @%#x total=%#x" % (i, base, total))
        ps = walk(data, base, total)
        all_patches += ps
    print("patches: %d" % len(all_patches))
    if out:
        for off, val in all_patches:
            struct.pack_into(">I", data, off, val)
        open(out, "wb").write(data)
        print("wrote %s" % out)

if __name__ == "__main__":
    main()
