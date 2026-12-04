#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""check_layers.py — 检查层文件是否齐全、大小是否与 manifest 一致"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.environ.get("WORK", os.path.expanduser("~/macos27-work"))

rows = []
for line in open(os.path.join(ROOT, "data", "layers.tsv")):
    p = line.split()
    if len(p) >= 3:
        rows.append((int(p[0]), int(p[1]), p[2]))

missing = mismatch = 0
for idx, expected, _ in rows:
    path = os.path.join(WORK, "layers", f"{idx:02d}.bin")
    if not os.path.exists(path):
        print(f"{idx:02d} MISSING {path}")
        missing += 1
        continue
    actual = os.stat(path).st_size
    if actual != expected:
        print(f"{idx:02d} SIZE expected={expected} actual={actual}")
        mismatch += 1

print(f"layers={len(rows)} missing={missing} size_mismatch={mismatch}")
sys.exit(0 if missing == 0 and mismatch == 0 else 1)
