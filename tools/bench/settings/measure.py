#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Measure one pane click using the direct-scanout serial and CLOCK_BOOTTIME."""
import argparse
import csv
from pathlib import Path

WIDTH, HEIGHT = 174, 154
SIZE = WIDTH * HEIGHT


def region(data, index):
    start = index * SIZE
    if index < 0 or start + SIZE > len(data):
        raise ValueError("invalid thumbnail index")
    return b''.join(data[start + y*WIDTH + 58:start + y*WIDTH + 172]
                    for y in range(14, 146))


def fraction(a, b):
    return sum(abs(x - y) > 12 for x, y in zip(a, b)) / len(a)


def measure(prefix):
    raw = Path(prefix + '.raw').read_bytes()
    if not raw or len(raw) % SIZE:
        raise ValueError("missing or truncated samples")
    with open(prefix + '.csv', newline='') as stream:
        stamps = {int(r[1]): int(r[0]) for r in csv.reader(stream)
                  if len(r) >= 2 and r[1].isdigit()}
    start = baseline = None
    rows = []
    for line in Path(prefix + '.log').read_text().splitlines():
        kind, *fields = line.split()
        if kind == 'C':
            if start is not None or baseline is None:
                raise ValueError("expected one click after a reference frame")
            start, dest = map(int, fields)
            if dest not in (2, 4):
                raise ValueError("unsupported destination")
            continue
        if kind != 'F':
            raise ValueError("invalid sample")
        _, _, serial, index, selected = map(int, fields)
        if index == -1:
            continue
        image = region(raw, index)
        if start is None:
            baseline = image
            continue
        if serial not in stamps:
            raise ValueError(f"missing display serial {serial}")
        elapsed = (stamps[serial] - start) / 1e6
        if elapsed >= 0:
            rows.append((elapsed, selected, image, fraction(baseline, image)))
    if not rows or rows[-1][1] != dest:
        raise ValueError("missing target page")
    sidebar = next((t for t, s, _, _ in rows if s == dest), None)
    changed = next((t for t, _, _, a in rows if a >= .044), None)
    if dest == 4:
        marker = "settled"
        final = rows[-1][2]
        ready = next((t for t, s, img, a in rows
                      if s == dest and a >= .044 and fraction(img, final) <= .0001), None)
    else:
        marker = "preview"
        ready = next((t for t, s, _, a in rows if s == dest and a >= .25), None)
    if None in (sidebar, changed, ready):
        raise ValueError("no measurable transition")
    print(f"{prefix} sidebar={sidebar:.0f} change={changed:.0f} {marker}={ready:.0f} ms")


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('prefix', nargs='+', help='sample path without .raw, .log or .csv')
    for name in cli.parse_args().prefix:
        measure(name)
