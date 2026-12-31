#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Accept the docked yudi keyboard over the input-day REC program. No device IO."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DAY = runpy.run_path(str(HERE.parent/'input-day/stage.py'))
digest, require, FLAGS, PANEL, N = (DAY[k] for k in ('digest', 'require', 'FLAGS', 'PANEL', 'N'))
HEADER = N/'keyboard-input.h'
BEFORE = '7240f9fe1d1f7047badf3c32bb17961d75d07a66f1216af7851894e2b7808bdf'
AFTER = '8b2978a4ba6c5f1eb7874c5bebe23d85bb46aed718e89793e358ef069346bc1d'
HOTPLUG = '9b79b89b506b76311d94b94e9c0e6f52f92cad1e245f3f9a28c2ac0d180619d3'
RESUME = 'f31010b927f0079ed467d6fac545a283e836e032925037f9c6d0ead44eac16ad'


def stage(tree):
    record = DAY['stage'](tree)
    require(digest(tree/HEADER) == BEFORE, 'keyboard source changed, rebase dock.patch first')
    patch = HERE/'dock.patch'
    sp.run(['patch', '--batch', '--forward', '--fuzz=0', '-s', '-p1', '-i', patch], cwd=tree, check=True)
    require(digest(tree/HEADER) == AFTER, 'unexpected keyboard projection')
    for path in (Path(__file__).resolve(), patch):
        record['inputs'][str(path.relative_to(ROOT))] = digest(path)
    require(digest(tree/N/'keyboard-hotplug.h') == HOTPLUG and digest(tree/N/'input-resume.h') == RESUME,
            'unexpected contact handling')
    record['keyboard'] = HOTPLUG
    record['projected'][str(N/'input-resume.h')] = RESUME
    record['keyboard_input'] = AFTER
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
        require(b'YUDI_REC_ACCESSIBILITY=1' in binary.read_bytes(), 'unexpected consumer')
        record.update(schema='rec-keyboard-dock-v1', sha256=digest(binary), flags=FLAGS,
                      installed=False, paired=False)
        (binary.parent/'keyboard-dock.json').write_text(json.dumps(record, indent=2, sort_keys=True)+'\n')
        binary.parent.rename(out)
        print(record['sha256'], out/PANEL)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    build(parser.parse_args().output)
