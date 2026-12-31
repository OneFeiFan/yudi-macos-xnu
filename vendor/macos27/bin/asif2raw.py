#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""asif2raw.py — 把 ASIF 稀疏镜像转成 raw 磁盘（带尺寸断言，防截断）

用法: asif2raw.py <asif.img> <disk.raw> [期望大小]

按逻辑块转换，物理文件的末块可能对应虚拟磁盘中间的任意位置。
"""
import os
import sys
import time

def read_chunk(reader, backing, chunk_size, size):
    """Only the final *physical* ASIF chunk may end inside a virtual read."""
    buf = reader.read(size)
    if len(buf) == size:
        return buf
    end = os.fstat(backing.fileno()).st_size
    if not buf or backing.tell() != end or len(buf) != end % chunk_size:
        raise ValueError("Unexpected short ASIF read")
    return buf.ljust(size, b"\0")


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2

    src, dst = sys.argv[1], sys.argv[2]
    expect = int(sys.argv[3]) if len(sys.argv) > 3 else None

    from dissect.hypervisor.disk.asif import ASIF
    backing = open(src, "rb")
    img = ASIF(backing)
    print(f"virtual disk : {img.size} bytes ({img.size / 2**30:.2f} GiB)")
    print(f"chunk        : {img.chunk_size}   block: {img.block_size}   guid: {img.guid}")
    if expect is not None and expect != img.size:
        print(f"!! 期望大小 {expect} 与镜像声明 {img.size} 不一致")
        return 3

    total = 0
    t0 = time.time()
    with backing, img.open() as reader, open(dst, "xb") as out:
        while total < img.size:
            # AlignedStream advances by the requested length even on a short
            # backing read. Never let one short chunk shift later extents.
            n = min(img.chunk_size, img.size - total)
            buf = read_chunk(reader, backing, img.chunk_size, n)
            out.write(buf)
            total += len(buf)
            if total % (1 << 30) < (16 << 20):
                speed = total / max(time.time() - t0, 1e-6) / 2**20
                print(f"  {total / 2**30:6.2f} GiB  {speed:6.1f} MiB/s", flush=True)

    assert total == img.size, (total, img.size)

    # 落盘后再核一次文件大小，防写缓冲/截断
    final = os.stat(dst).st_size
    print(f"done: {total} bytes written, file size on disk = {final}")
    if final != img.size:
        print("!! 文件大小与虚拟盘不一致")
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
