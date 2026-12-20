#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Print an inclusive subset of the stock 2023.01 entries for glmark2 -f."""
import argparse
import re
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("build", type=Path, help="output of build-glmark2.sh")
parser.add_argument("first", type=int, help="first untested entry, numbered from 1")
parser.add_argument("last", nargs="?", type=int, default=33)
args = parser.parse_args()
header = args.build / "upstream/src/default-benchmarks.h"
entries = re.findall(r'^\s*benchmarks\.push_back\("([^"]+)"\);\s*$', header.read_text(), re.M)
if len(entries) != 33 or len(set(entries)) != 33:
    parser.error("expected the 33 distinct entries in glmark2 2023.01")
if not 1 <= args.first <= args.last <= len(entries):
    parser.error("expected 1 <= first <= last <= 33")
for entry in entries[args.first-1:args.last]:
    print(entry)
