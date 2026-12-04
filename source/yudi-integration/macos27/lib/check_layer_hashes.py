#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""check_layer_hashes.py — 逐层 SHA256 与 manifest 比对"""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.environ.get("WORK", os.path.expanduser("~/macos27-work"))

rows = []
for line in open(os.path.join(ROOT, "data", "layers.tsv")):
    p = line.split()
    if len(p) >= 3:
        rows.append((int(p[0]), p[2].split(":", 1)[1]))

bad = 0
for idx, expected in rows:
    path = os.path.join(WORK, "layers", f"{idx:02d}.bin")
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    actual = h.hexdigest()
    if actual != expected:
        print(f"{idx:02d} HASH MISMATCH expected={expected} actual={actual}")
        bad += 1

print(f"layers={len(rows)} hash_mismatch={bad}")
sys.exit(0 if bad == 0 else 1)
