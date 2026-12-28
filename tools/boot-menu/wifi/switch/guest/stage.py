# SPDX-License-Identifier: MIT
"""Add the guest-side LEAVE scan barrier to a fresh desktop projection only."""
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess

HERE = Path(__file__).resolve().parent
WIFI = HERE.parents[1]
ROOT = WIFI.parents[2]
SOURCE = {
    'station-probe.cpp': 'ababdbf455b74b930dc4dab936d2fd9b9b9ddfb67cd6d940e5c9a6c8e01100c9',
    'leave-guest.inc': '33b599becb887c4af6e3110338c9706d7e43c8ea39768c2b3bd1e491d0f81dd7',
    'decision.inc': 'f1abdfe16c74914108c45e200c036b4ce3cfa6ad8ddb415ef65e645a1a683ddd',
    'skywalk-workloop.inc': 'b072b1c4bd2a2498dda512c801d43cabdbc16cbb44b377e54900f87a343fee10',
}


def stage(output):
    path = Path(output)
    if path.is_symlink() or path.exists() or ROOT / 'out' not in path.resolve().parents:
        raise ValueError('choose a new disposable output under out/')
    folder = runpy.run_path(str(WIFI / 'desktop/stage.py'))['stage'](path.resolve())
    if folder.resolve() != path.resolve() / WIFI.relative_to(ROOT):
        raise ValueError('unexpected desktop output')
    for key, expected in SOURCE.items():
        item = folder / key
        if item.is_symlink() or sha256(item.read_bytes()).hexdigest() != expected:
            raise ValueError(f'unreviewed desktop input {key}')
    subprocess.run(['patch', '--batch', '--fuzz=0', '--forward', '--no-backup-if-mismatch',
                    '-p1', '-i', HERE / 'after-leave.patch'], cwd=folder, check=True)
    return folder
