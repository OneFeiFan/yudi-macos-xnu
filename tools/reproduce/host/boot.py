#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Verify and combine the local Android ramdisk and measured FKI image, offline."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import tempfile

ROOT = Path(__file__).resolve().parents[3]


def build(base, kernel, dest):
    if os.path.lexists(dest) or not dest.parent.is_dir():
        raise ValueError('choose a new file in an existing output directory')
    if any(p.is_symlink() or not p.is_file() for p in (base, kernel)):
        raise ValueError('expected two regular input files')
    expected = json.loads((ROOT/'manifests/native-rec.json').read_text())['boot_sha256']
    recipe = runpy.run_path(str(ROOT/'tools/boot-menu/memory/fit/pair.py'))
    image = recipe['assemble'](base.read_bytes(), kernel.read_bytes())
    if sha256(image).hexdigest() != expected:
        raise ValueError('unexpected Boot image')
    with tempfile.NamedTemporaryFile(dir=dest.parent) as tmp:
        tmp.write(image)
        tmp.flush()
        os.link(tmp.name, dest)
    print('BOOT_EXACT', expected)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('android_boot', 'kernel_image', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(args.android_boot, args.kernel_image, args.output)
