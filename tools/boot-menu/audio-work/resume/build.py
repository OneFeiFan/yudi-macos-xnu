#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build only an opt-in REC audio resume candidate. No installation or activation."""
import argparse
import json
import os
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
J = runpy.run_path(str(HERE.parent/'joint/build.py'))
N = J['N']
digest = J['digest']
check = J['check']
ELF = 'yudi-native-display'
PATCHED = {N/'audio-output.h':'3cabb71c54f571c5a87fe66c7cdd1d05e06fee804b4271cc59a9416a08eb42bb',
           N/'audio-host/arc-sink.h':'40fe7e9db2f4000ee707895aae1c17c28242826986be0c2ff09913b31203f09a'}


def stage(tree, baseline=False):
    info = J['stage'](tree)
    for name, sha in PATCHED.items():
        check(digest(tree/name) == sha, 'review changed audio file '+str(name))
    if baseline:
        return info
    header = N/'audio-host/wake.h'
    copy2(HERE/'wake.h', tree/header)
    sp.run(['patch','--batch','--forward','-s','-p1','-F0','-i',HERE/'wake.patch'],
           cwd=tree,check=True)
    info['resume'] = {str(k):digest(tree/k) for k in (*PATCHED, header)}
    for name, sha in info['joint'].items():
        check(digest(tree/name) == sha, 'joint projection changed '+name)
    for file in ('build.py','wake.h','wake.patch'):
        p = HERE/file
        info['inputs'][str(p.relative_to(ROOT))] = digest(p)
    return info


def evidence(pair, desktop, delivery, info):
    locks = [(pair/'joint.json', '4cfac29d69ea0379b30b27058757032c656f26541efb32538df6306776e053ce'),
             (desktop/'pair/audio-desktop.json', '50a4f1116a92344be8c751da25a906c95be6a26ad16c9bc60ab6cd8134d21ab3'),
             (desktop/'host/compatibility.json', '1ab5941e9935d7c11a812240da81f98dbf0935263616585295c4be81e60fae13'),
             (delivery/'inspection.json', '58502523d2ff780759516027677a4d561d07ba6aab930249f4482c1cd39a9a70')]
    for path, sha in locks:
        check(digest(path)==sha, 'review different parent '+path.name)
    joint, kc, host, hal = (json.loads(p.read_text()) for p, _ in locks)
    for key in ('joint','base','route','owner','parents'):
        check(info[key]==joint[key], 'changed parent '+key)
    for launcher in joint['launchers']:
        rel = 'tools/device-launch/'+launcher
        info['inputs'][rel] = digest(ROOT/rel)
    check(all(info['inputs'].get(k)==v for k,v in joint['inputs'].items()),
          'changed joint input')
    check(joint['flags']==J['FLAGS'],'different input features')
    ref = hal['desktop']
    check(kc['kc']==ref['kc']==host['kc']==digest(desktop/'pair/kc.bin'), 'different KC')
    check(host['module']['sha256']==ref['module']==digest(desktop/'host/xnu.ko'), 'different FKI')
    check(host['owner']==ref['owner']==info['owner'], 'different owner')
    check(host['joint']==ref['bridge']==joint['artifacts'], 'different bridge pair')
    for key, sha in joint['artifacts'].items():
        check(digest(pair/key)==sha, 'different parent '+key)
    archive = digest(delivery/'XnuAudio-arm64e-cross.tar.gz')
    check(archive=='d5bda573a0481b41ac5e76bf35e9937fba50429685cf5ee656873f6b74b298b2', 'different HAL')
    return dict(receipts={p.name:v for p,v in locks}, kc=kc['kc'], module=ref['module'],
                hal=hal['bundle']['binary'],archive=archive,
                network=kc['objects']['network'],parent=joint['artifacts'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('pair','desktop','delivery','target'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    target = args.target.resolve()
    check(target.is_relative_to(ROOT/'out') and not target.exists(),'choose a new out/ directory')
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        tree = Path(tmp)
        info = stage(tree)
        info['reference'] = evidence(args.pair,args.desktop,args.delivery,info)
        sp.run(['bash',N/'build.sh',tree/'bin'],cwd=tree,
               env=dict(os.environ,**J['FLAGS']),check=True,stdout=sp.DEVNULL)
        exe = tree/'bin'/ELF
        data = exe.read_bytes()
        for key in ('YUDI_REC_ROUTE_FD','YUDI_REC_ARC','YUDI_REC_MUTE','USB-Audio','YUDI_REC_ACCESSIBILITY=1'):
            check(key.encode()+b'\0' in data, 'missing gate '+key)
        sha = digest(exe)
        check(sha!=info['reference']['parent'][ELF], 'unchanged ELF')
        info.update(schema='audio-resume-1', flags=J['FLAGS'],installable=False, deployed=False,
                    replacement={ELF:sha},compiler=sp.check_output(
                        ['aarch64-linux-gnu-gcc','-dumpfullversion'],text=True).strip())
        (tree/'bin/resume.json').write_text(json.dumps(info,indent=2,sort_keys=True)+'\n')
        (tree/'bin').rename(target)
        print(sha, target/ELF)


if __name__=='__main__':
    main()
