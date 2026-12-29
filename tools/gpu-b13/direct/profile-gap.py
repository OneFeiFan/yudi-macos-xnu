#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare explicit decoder cases. Never treat the presence of a case as proof of support."""
import argparse
import csv
from pathlib import Path
import re
import sys


def cases(folder, generated):
    source = (folder / "server.c").read_text()
    switch = "switch (h.op) {"
    include = '#include "gen_server.inc"'
    if switch not in source or source.count(include) != 1:
        raise ValueError("review the paired decoder layout")
    body = source.split(switch, 1)[1].replace(include, (generated / "gen_server.inc").read_text())
    return set(re.findall(r"\bcase OP_(\w+):", body))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path, help="paired-host.sh output")
    parser.add_argument("arm", type=Path, help="build.sh output with YUDI_TU_SERVER=1")
    parser.add_argument("table", type=Path, help="category, name and count separated by tabs")
    args = parser.parse_args()
    wire = args.arm / "wire"
    ops = (wire / "gen_ops.h").read_text()
    if ops != (args.host / "gen_ops.h").read_text():
        raise ValueError("mismatched B13 versions")
    stock = cases(args.host / "paired/source/xnulinux/gpu/xnu-m2v-remote", args.host)
    direct = cases(wire, wire)
    ids = re.findall(r"\bOP_(\w+)", ops.split("OP_COUNT")[0])
    names = re.findall(r'"(\w+)"', ops.split("op_names[] = {")[1].split("};")[0])
    if (len(ids) != len(names) or len(set(names)) != len(ids)
            or not direct <= stock <= set(ids)):
        raise ValueError("review generated op names or cases")
    lookup = dict(zip(names, ids))
    print(f"explicit cases B13={len(stock)} Turnip={len(direct)}", file=sys.stderr)
    output = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    output.writerow(("category", "name", "count", "decoder"))
    seen = set()
    with args.table.open() as f:
        rows = csv.reader(f, delimiter="\t")
        if next(rows) != ["category", "name", "count"]:
            raise ValueError("unexpected column names")
        for kind, name, count in rows:
            if (kind not in ("request", "render", "local") or not re.fullmatch(r"\w+", name)
                    or not count.isdecimal() or (kind, name) in seen):
                raise ValueError("invalid or duplicated metric")
            seen.add((kind, name))
            op = lookup.get(("render_encoder_" if kind == "render" else "") + name)
            if kind == "local":
                state = "local"
            elif op not in stock:
                state = "review"
            else:
                state = "case" if op in direct else "missing"
            output.writerow((kind, name, count, state))


if __name__ == "__main__":
    main()
