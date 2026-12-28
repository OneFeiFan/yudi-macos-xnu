#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild only the reviewed OrangeFox GUI changes in a private overlay."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
BASE = MENU/'session/relink.py'
PROFILE = HERE.parent/'rescue/bundle.py'
HEADER = '015ff56e8f38cad12b10d32ffe80ce8a39b579e233ffe55356786d02ad4874fc'
SELECTOR = '13a22fa831e30292c1abe3a97e980c33d1865e584b97c0791014a6f3541759d5'
RECOVERY = 'bb6ec435ce0bcb71a02977e58adeb59a7dd318f0f90621f6a8f0967cc3ae5a3a'
PEN = '481b4b63c1c4420b20109ff7b2bdaec1506e8a801c5d0c675d7f4b54f9255f32'
IMAGE = '01e9da6a69e2ca4bf05a54a99b703917454291c02e7559a1ec9099b840ff3b56'
SWITCH = '02dd67b7b1d19fdc21374a66701dc2ce5335eec82216e902986fc7eacafbb81e'
BEFORE = '45d6ecb2c7433fa3d3d7b58517344f536c1d779019c19dcc80c47482b0ee828f'
UI = runpy.run_path(str(BASE))
DAY = runpy.run_path(str(PROFILE))
digest, require = UI['digest'], UI['require']


def controls():
    data = DAY['project']()
    hdr, selector = data['next-rec/yudi-once.hpp'], data['next-rec/select-kit.sh']
    require(sha256(hdr).hexdigest() == HEADER and sha256(selector).hexdigest() == SELECTOR,
            'review required for new selection policy')
    return hdr, selector


def project(folder):
    require(ROOT/'out' in folder.parents and folder.name=='menu' and
            not os.path.lexists(folder.parent/'history'), 'expected new menu')
    table = UI['inputs']()
    require(all(digest(folder/key)==value for key,value in table.items()), 'wrong GUI inputs')
    hdr, _ = controls()
    target = folder/UI['H']
    require(target.stat().st_nlink == 1, 'shared source')
    target.write_bytes(hdr)


def verify(folder):
    hdr, selector = controls()
    link = folder/'history'
    raw = (link/'recovery').read_bytes()
    require(raw[:6]==b'\x7fELF\x02\x01' and raw[18:20]==b'\xb7\x00' and
            sha256(raw).hexdigest() == RECOVERY, 'stale recovery')
    for marker in (*DAY['REJECT'], 'gesture', 'stop', 'YUDI_REC1', 'restore-reviewed'):
        require(marker.encode()+b'\0' in raw, 'missing GUI marker '+marker)
    require((link/'patched'/UI['H']).read_bytes()==hdr, 'wrong linked header')
    return raw, selector


def build(out):
    require(ROOT/'out' in out.parents and out==out.resolve() and not os.path.lexists(out),
            'choose a fresh directory under out/')
    for file, expected in [
        (BASE, 'eba0a103f3b4836d562e2208f2c06d258d3cd2dd46e636b3f24b4a1dc3286c4a'),
        (UI['ORIG']/'inputs.sha256','965762b84cdee91886db0cee2d9ae2954e8ae131bd81ae1dc607bebd8249e632'),
        (UI['KIT']/'SHA256SUMS','f984d805568ce11d6ae5bcf402fa9dd50be34f595cec9744e682080ce5c9fdb0'),
        (UI['GUARD'],'407b04249197402057530260489b31137cc84e0658e192cfda1d08ad36c1768a')]:
        require(digest(file)==expected, 'different input '+file.name)
    sources = UI['inputs']()
    script, recipe = UI['recipe']()
    recipe = DAY['edit'](recipe, '$here/session/relink.py', '$here/joint-day/home/menu.py')
    out.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    tmp = out.parent/'tmp'
    tmp.mkdir(mode=0o700,exist_ok=True)
    require(tmp.resolve()==tmp,'temporary directory is a link')
    env = {k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
    env.update(YUDI_REC_FILES='1', YUDI_REC_APPROVE='1', YUDI_REC_JOINT_MENU='1',
               YUDI_REC_ONBOARD='1', YUDI_REC_SWITCH_DIR=str(UI['BASE']), TMPDIR=str(tmp),
               PYTHONDONTWRITEBYTECODE='1', GIT_OPTIONAL_LOCKS='0')
    base = (UI['ORIG']/'source').read_text().strip()
    subprocess.run(['nice','-n','4','bash','-c',recipe,script,base,UI['ORIG'],out,
                    '--history',UI['KIT']],env=env,cwd=ROOT,check=True)
    actual = {k:digest(out/'menu'/k) for k in sources}
    require(actual == {**sources,UI['H']:HEADER}, 'unrelated menu change')
    raw, _ = verify(out)
    proof = dict(schema='rec-home-gui-v1', installed=False, header=HEADER, selector=SELECTOR,
                 sha256=sha256(raw).hexdigest(), sources=actual, script=digest(script),
                 planned=len((out/'history/plan.log').read_text().splitlines()))
    (out/'menu.json').write_text(json.dumps(proof,indent=2,sort_keys=True)+'\n')
    print('guarded recovery menu',proof['sha256'])


if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)==3 and sys.argv[1]=='--project':
        project(Path(sys.argv[2]).resolve())
    elif len(sys.argv)==2:
        build(Path(sys.argv[1]).absolute())
    else:
        raise SystemExit('menu.py out/NEW_PATH')
