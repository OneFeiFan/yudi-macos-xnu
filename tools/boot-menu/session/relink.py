#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Incremental recovery GUI for guarded rollback and stop-request history."""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
MENU = HERE.parent
ROOT = MENU.parents[1]
OUT = ROOT/'out'
ORIG = OUT/'fox-image-1227/candidate'
BASE = OUT/'rec-airfix-1228/native/projection'
LIVE = OUT/'rec-wake-joint-1228/final'
KIT = OUT/'rec-firstuse-1228/image/kit'
OLD = 'f33f98613f4388467d725b1195f285d4f2fbdc00e681b10e36748f79ab46dfd0'
H = 'gui/yudi-once.hpp'
GUARD = MENU/'restore-safety/stage.py'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(p):
    require(p.is_file() and not p.is_symlink(), 'missing input '+str(p))
    return sha256(p.read_bytes()).hexdigest()


def header(source: str) -> str:
    """Project only the two stop intents on the exact guarded history parser."""
    safety = runpy.run_path(str(GUARD))
    source = safety['header'](source)
    anchor = 'step != "launch" && step != "monitor" && step != "cleanup") return bad;'
    return safety['edit'](source, anchor, '''step != "launch" && step != "monitor" && step != "stop" &&
        step != "gesture" && step != "cleanup") return bad;''')


def inputs():
    require(digest(BASE/'switch.json') == '3b9cdf220015d114d02683117a09fa2e6f3ba889a6fd00fcf00300f2cc42a31e',
            'unknown source overlay')
    require(digest(LIVE/'projection/switch.json') == 'ccdedca6632795985450c91bc514d86850d5c32766f4859bb62c2303a09c10b9',
            'unknown target overlay')
    selected = {}
    for folder in (BASE, LIVE/'projection'):
        files = json.loads((folder/'switch.json').read_bytes())['files']
        gui = {k:v for k,v in files.items() if k.startswith('gui/') or k=='partitions.hpp'}
        require(set(gui) == {'partitions.hpp'} | {str(p.relative_to(folder)) for p in (folder/'gui').rglob('*')
                                              if p.is_file()}, 'unchecked GUI source')
        for k,v in gui.items():
            require(digest(folder/k)==v, 'changed source '+k)
        require(not selected or selected==gui, 'source and live GUI mismatch')
        selected = gui
    require(digest(BASE/'menu.patch')==digest(LIVE/'projection/menu.patch'), 'different menu patch')
    return selected


def project(folder):
    sources=inputs()
    require(all(digest(folder/name)==value for name,value in sources.items()), 'recreated menu mismatch')
    path=folder/H
    path.write_text(header(path.read_text()))
    print('GUARDED_HISTORY_HEADER',digest(path), flush=True)


def recipe():
    script = MENU/'relink-mtp.sh'
    require(digest(script)=='f6d97b4894cff503993f89288cc7dc217cda34c703a14b2720845cd21f7eac4b',
            'review changed incremental recipe')
    text = script.read_text()
    # Keep all --history and switch checks, including deterministic replay
    # from the original OrangeFox inputs. No writes to the original recipe.
    checkpoint = 'python3 -IB "$here/wifi/switch/menu/release.py" overlay "$dual" "$out/menu"'
    for old,new in (
        (checkpoint,checkpoint+'\n                python3 -IB "$here/session/relink.py" --project "$out/menu"'),
        ('ninja -j6 ', 'ninja -j3 '),
        ('env -i HOME="$dest/home"', 'env -i TMPDIR="$dest/home" HOME="$dest/home"'),
        ('wc -l "$dest/plan.log"', '''wc -l "$dest/plan.log"
[[ $(wc -l < "$dest/plan.log") -le 240 ]] || { echo 'unexpected full build' >&2; exit 1; }'''),
    ):
        require(text.count(old)==1, 'unexpected recipe boundary')
        text=text.replace(old,new)
    return script,text


def build(output):
    require(not output.exists() and not output.is_symlink(), 'use a new destination')
    out = output.resolve()
    require(OUT in out.parents and out.name not in ('menu','history'), 'choose a new directory below out')
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = out.parent/'tmp'
    tmp.mkdir(mode=0o700, exist_ok=True)
    require(tmp.resolve()==tmp, 'unexpected scratch path')
    checks = {
        ORIG/'inputs.sha256':'965762b84cdee91886db0cee2d9ae2954e8ae131bd81ae1dc607bebd8249e632',
        KIT/'SHA256SUMS':'f984d805568ce11d6ae5bcf402fa9dd50be34f595cec9744e682080ce5c9fdb0',
        GUARD:'407b04249197402057530260489b31137cc84e0658e192cfda1d08ad36c1768a',
        LIVE/'image/recovery.img':'5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901',
    }
    for p,sha in checks.items():
        require(digest(p)==sha,'unreviewed input '+str(p))
    require(OLD+'  system/bin/recovery' in (LIVE/'image/ramdisk.sha256').read_text().splitlines(),
            'wrong source executable')
    before = inputs()
    script,text=recipe()
    env = {k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
    env.update(YUDI_REC_FILES='1', YUDI_REC_APPROVE='1', YUDI_REC_JOINT_MENU='1',
               YUDI_REC_ONBOARD='1', YUDI_REC_SWITCH_DIR=str(BASE), TMPDIR=str(tmp),
               PYTHONDONTWRITEBYTECODE='1', GIT_OPTIONAL_LOCKS='0')
    base=(ORIG/'source').read_text().strip()
    subprocess.run(['nice','-n','4','bash','-c',text,script,base,ORIG,out,'--history',KIT],
                   env=env,cwd=ROOT,check=True)
    generated = out/'menu'
    built = out/'history'
    after={k:digest(generated/k) for k in before}
    expected=sha256(header((BASE/H).read_text()).encode()).hexdigest()
    require(after=={**before,H:expected} and digest(built/'patched'/H)==expected, 'unexpected source delta')
    exe=built/'recovery'
    raw=exe.read_bytes()
    require(raw[:6]==b'\x7fELF\x02\x01' and raw[18:20]==b'\xb7\x00' and digest(exe)!=OLD,
            'unexpected executable')
    for s in (runpy.run_path(str(GUARD))['FAILED'], 'gesture','stop','YUDI_REC1','restore-reviewed'):
        require(s.encode()+b'\0' in raw, 'missing marker '+s)
    record = dict(schema='guarded-menu-v1', deployed=False, previous=OLD, sha256=digest(exe),
                  sources=before, header=expected, script=digest(script), generator=digest(Path(__file__)),
                  inputs={str(p.relative_to(ROOT)):v for p,v in checks.items()},
                  planned=len((built/'plan.log').read_text().splitlines()))
    (out/'menu.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
    print('YUDI_GUARDED_MENU',record['sha256'],exe)


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--project':
        folder=Path(sys.argv[2]).resolve()
        require(OUT in folder.parents and folder.name=='menu' and not (folder.parent/'history').exists(),
                'expected pre-build menu')
        project(folder)
    elif len(sys.argv)==2:
        build(Path(sys.argv[1]))
    else:
        raise SystemExit('usage: python3 -IB tools/boot-menu/session/relink.py out/NEW_LINK')
