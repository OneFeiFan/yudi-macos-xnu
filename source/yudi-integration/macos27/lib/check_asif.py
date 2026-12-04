#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""check_asif.py — 用 manifest 里的 uncompressed-content-digest 校验 asif.img 的每一段

这是整条链上最重要的一道校验：
  - 它能证明「层序正确」且「解码正确」
  - 任何一层对不上，都不要继续往下走
"""
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.environ.get("WORK", os.path.expanduser("~/macos27-work"))

manifest = json.load(open(os.path.join(ROOT, "data", "manifest.json")))
layers = [
    l for l in manifest.get("layers", [])
    if l.get("mediaType", "").endswith("tart.disk.v2")
]

img_path = os.path.join(WORK, "asif.img")
img_size = os.path.getsize(img_path)
print(f"disk layers in manifest: {len(layers)}")
print(f"asif.img size: {img_size}")

offset = 0
bad = 0
with open(img_path, "rb") as f:
    for i, layer in enumerate(layers, 1):
        ann = layer.get("annotations", {})
        size = int(ann.get("org.cirruslabs.tart.uncompressed-size", "0"))
        expected = ann.get("org.cirruslabs.tart.uncompressed-content-digest", "")

        h = hashlib.sha256()
        remaining = size
        f.seek(offset)
        while remaining > 0:
            b = f.read(min(1 << 20, remaining))
            if not b:
                break
            h.update(b)
            remaining -= len(b)

        actual = "sha256:" + h.hexdigest()
        if remaining or actual != expected:
            print(f"layer {i:02d} MISMATCH offset={offset} size={size} "
                  f"expected={expected} actual={actual} remaining={remaining}")
            bad += 1
        offset += size

print(f"checked={len(layers)} bad={bad} end_offset={offset}")
if bad or offset != img_size:
    print("ASIF_CHECK_FAIL")
    sys.exit(1)
print("ASIF_CHECK_PASS")
