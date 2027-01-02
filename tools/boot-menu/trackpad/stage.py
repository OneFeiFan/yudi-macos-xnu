#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add the cover's touchpad and mice to the REC display program. No device IO."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DOCK = runpy.run_path(str(HERE.parent/'keyboard-dock/stage.py'))
digest, require, PANEL, N = (DOCK[k] for k in ('digest', 'require', 'PANEL', 'N'))
FLAGS = dict(DOCK['FLAGS'], YUDI_REC_POINTER='1')


def stage(tree):
    record = DOCK['stage'](tree)
    sp.run(['patch', '--batch', '--forward', '--fuzz=0', '-s', '-p1', '-i', HERE/'native.patch'], cwd=tree, check=True)
    headers = (HERE/'trackpad.h', HERE/'cursor-plane.h',
               ROOT/'source/xnulinux/kexts/XnuDisplay/CursorPlane.h', ROOT/'source/xnulinux/kexts/XnuInput/YudiPad.h')
    for path in headers:
        (tree/N/path.name).write_bytes(path.read_bytes())
    for path in (HERE/'stage.py', HERE/'native.patch', *headers):
        record['inputs'][str(path.relative_to(ROOT))] = digest(path)
    return record


def build(out):
    require(not out.is_symlink() and not out.exists(), 'use new build directory')
    out = out.resolve()
    require(ROOT/'out' in out.parents, 'choose output under out/')
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as scratch:
        tree = Path(scratch)
        record = stage(tree)
        binary = tree/'bin'/PANEL
        sp.run(['bash', N/'build.sh', binary.parent], cwd=tree, check=True, stdout=sp.DEVNULL,
               env=dict(os.environ, TMPDIR=scratch, **FLAGS))
        require(b'YUDI_TRACKPAD_READY' in binary.read_bytes(), 'unexpected consumer')
        record.update(schema='rec-trackpad-v1', sha256=digest(binary), flags=FLAGS, installed=False, paired=False)
        (binary.parent/'trackpad.json').write_text(json.dumps(record, indent=2, sort_keys=True)+'\n')
        binary.parent.rename(out)
        print(record['sha256'], out/PANEL)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
