#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Produce the input-recovery panel in an unsealed guided REC build."""
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
BUILD=runpy.run_path(str(HERE/'build.py'))
ROOT=BUILD['ROOT']
PANEL='device/xiaomi/yudi/recovery/root/system/bin/yudi-native-display'
GUIDED='b7d2d7328a8d14e8bf4159c837e2bd850acf7c8a7b9c3c7497a56b4032b57b94'


def project(tmp):
    tree=tmp/'projection'
    record=BUILD['stage'](tree)
    opts=dict(os.environ,YUDI_REC_PEN='1',YUDI_REC_KEYBOARD='1',YUDI_REC_ACCESSIBILITY='1',
              YUDI_REC_AUDIO='0')
    subprocess.run(['bash','tools/boot-native/build.sh',tmp/'bin'],cwd=tree,env=opts,check=True)
    panel=tmp/'bin/yudi-native-display'
    if b'YUDI_REC_ACCESSIBILITY=1' not in panel.read_bytes():
        raise ValueError('missing keyboard shortcut')
    digest=BUILD['digest'](panel)
    if digest==GUIDED:
        raise ValueError('unchanged panel')
    print('Input wake sources',record['native'],record['keyboard'],'output',digest)
    return panel,digest


def install(dst):
    # repack-panel.sh supplies a new staging directory, never a prior image.
    if (not dst.is_absolute() or dst.resolve()!=dst or ROOT/'out' not in dst.parents
            or dst.name!='kit' or (dst.parent/'recovery.img').exists()
            or (dst.parent/'SHA256SUMS').exists()):
        raise ValueError('expected a new unsealed kit in out/')
    recipe=runpy.run_path(str(HERE.parent/'input-pair.py'))
    if recipe['kit_inputs'](dst)[PANEL]!=GUIDED:
        raise ValueError('expected original guided pen + keyboard build')
    table=dst/'SHA256SUMS'
    original=table.read_bytes()
    row=f'{GUIDED}  {PANEL}\n'.encode()
    if original.count(row)!=1:
        raise ValueError('unexpected panel entry')
    with TemporaryDirectory(dir=dst.parent) as work:
        work=Path(work)
        panel,digest=project(work)
        new=work/'SHA256SUMS'
        new.write_bytes(original.replace(row,f'{digest}  {PANEL}\n'.encode()))
        panel.chmod(0o755)
        panel.replace(dst/PANEL)
        new.replace(table)
        if recipe['kit_inputs'](dst)[PANEL]!=digest:
            raise ValueError('mismatched resume overlay')


if __name__=='__main__':
    install(Path(sys.argv[1]))
