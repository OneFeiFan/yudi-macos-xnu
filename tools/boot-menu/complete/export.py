#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export only the matched, booted REC family bundle. Local private artifact, no flashing."""
from pathlib import Path
import json
import os
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
RECIPE = runpy.run_path(str(HERE/'family.py'))
B = RECIPE['BASE']
BASE = B['DEST']
SOURCE = BASE/'family'
LAUNCHER = 'b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611'
ARCHIVE = '2d2acf1a8b6af1d9c829c63242f5e90ddb7a1cb8a0af207eda6177dcc87033f5'
INSTALLER = 'aa1d65799daee07d9613cd7cdb5d0aefa114979421a8ce8e91b23e3e6a5925f7'
expect, digest, pin = B['need'], B['sha'], B['pin']


def export():
    os.umask(0o077)
    target = BASE/('yudi-'+LAUNCHER[:16])
    expect(target.resolve()==target and not os.path.lexists(target), 'new local export required')
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        d = Path(temp)/'private'
        d.mkdir()
        kit = SOURCE/'installer'
        pin(kit/'SHA256SUMS',INSTALLER)
        incoming = SOURCE/'prepared'
        names = {'select-kit.sh','stage-kit.sh','recovery.sh','candidate.conf','kit-'+LAUNCHER[:16]+'.tar.gz'}
        expect({p.name for p in incoming.iterdir()}==names, 'unexpected payload')
        expect(not any(p.is_symlink() or not p.is_file() for p in incoming.iterdir()), 'non-file input')
        shutil.copytree(incoming,d/'prepared')
        for src, name, h in ((B['BOOT'],'boot.img',B['FIT']['BOOT']),
                             (B['NEW']/'image/recovery.img','recovery.img',B['REC'])):
            shutil.copyfile(src,d/name)
            pin(d/name,h)
        report=json.loads((SOURCE/'bundle.json').read_bytes())
        expect(report['boot']==B['FIT']['BOOT'] and report['module']==B['FIT']['MODULE'] and
               report['installer']==INSTALLER and report['launcher']==LAUNCHER and
               report['archive']==ARCHIVE and report['matched']['recovery']==B['REC'] and
               report['kc']==RECIPE['KC'] and report['ordered'] is False, 'unknown selection')
        archive = d/'prepared'/report['matched']['archive']
        pin(archive, ARCHIVE)
        pin(d/'prepared/recovery.sh','12f5c19d0e06e8e18c2bee32a57a4ba5111c749a227f70347534a0030c27b623')
        expect((d/'prepared/candidate.conf').read_text()==
               f'revision=kit-{LAUNCHER[:16]}\nlauncher_sha256={LAUNCHER}\n', 'wrong default')
        for p in (d/'prepared').iterdir():
            if p.name!='recovery.sh':
                expect(digest(p) in (d/'prepared/recovery.sh').read_text(), 'unbound file '+p.name)
        report.update(booted_cores=8, measured_mib=9216, native_wifi_switch_verified=False,
                      clean_shutdown_verified=False, device='yudi', private=True)
        (d/'bundle.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
        table=''.join(digest(p)+'  '+str(p.relative_to(d))+'\n' for p in sorted(d.rglob('*')) if p.is_file())
        (d/'SHA256SUMS').write_text(table)
        expect(not os.path.lexists(target),'occupied')
        d.rename(target)
        print(target.name, digest(target/'SHA256SUMS'))


if __name__=='__main__':
    export()
