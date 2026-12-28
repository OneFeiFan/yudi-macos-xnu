#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bind an offline FIT1 candidate to its runtime and REC launch path. No device I/O."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FIT = runpy.run_path(str(HERE.parent/'pair.py'))
PREP = runpy.run_path(str(HERE.parent/'installer.py'))
LOCAL = runpy.run_path(str(HERE.parents[2]/'rec-local.py'))
OUT, need, sha = FIT['OUT'], FIT['check'], FIT['sha']
ROOT = OUT.parent
BOOT = '691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2'
REC = '917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83'
PARENT = 'e6902345719593a563df71471b3754a7f46fbe8f7467b3e877d3fc7988153b97'
PROBE = 'device-launch/boot-probe.sh'
PREVIOUS = 'e2210effed4d69064d9b26878684d018ef53543fd8427853a8fbfad286fa34ed'
BUILD_ID = 'd8e7b436b46c6ff9431ad659a8381da7a6d2c6a7'
NOTES = bytes.fromhex('0600000001000000000100004c696e757800000000000000'
                      '040000001400000003000000474e5500'+BUILD_ID)
MODULE = FIT['MODULE']
SUM = '''test "$(sha256sum "$here/modules/xnu.ko" | cut -d ' ' -f1)" = @MODULE_SHA@ || fail 'candidate writer checksum'
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def guard():
    data = (HERE/'guard.sh.in').read_text()
    for token, value in (('NOTES',digest(NOTES)),('BOOT',BOOT),('ID',BUILD_ID),
                         ('TAG',BOOT[:16]),('MOD',MODULE[:16])):
        key = '@FIT_'+token+'@'
        need(data.count(key)==1, 'guard lacks '+key)
        data = data.replace(key, value)
    need(data.count('@MODULE_SHA@')==1 and '@FIT_' not in data,'guard token mismatch')
    return data


def project(before, module='@MODULE_SHA@'):
    """Relocate the existing module check so memory-only preflight also checks it."""
    anchor = 'phase=memory\n'
    old = SUM.replace('@MODULE_SHA@',module)
    need(before.count(old)==before.count(anchor)==before.count(module)==1 and
         'phase=fit_pair' not in before and before.index(anchor)<before.index(old),
         'unexpected baseline probe')
    return before.replace(old,'').replace(anchor,guard().replace('@MODULE_SHA@',module)+anchor)


def check_boot(path):
    need(path.is_file() and not path.is_symlink() and path.stat().st_size==FIT['BASE']['SIZE'],
         'expected a private FIT1 boot file')
    raw = path.read_bytes()
    need(digest(raw)==BOOT,'unexpected Boot')
    _, kernel, _ = FIT['parts'](raw)
    need(digest(kernel)==FIT['IMAGE'] and kernel.count(NOTES)==1,
         'Boot kernel or notes mismatch')


def derive(source,dest):
    need(sha(source/'SHA256SUMS')==PARENT, 'unexpected FIT1 installer')
    PREP['PAIR']['check'](source)
    need(sha(source/PREP['WRITER'])==MODULE and sha(source/PREP['VERSIONS'])==FIT['ABI'],
         'wrong module or export table')
    shutil.copytree(source,dest)
    probe = dest/PROBE
    old = sha(probe)
    probe.write_text(project(probe.read_text()))
    table = dest/'SHA256SUMS'
    t = table.read_text()
    need(t.count(old)==1, 'expected one boot probe')
    table.write_text(t.replace(old,sha(probe)))
    PREP['PAIR']['check'](dest)


def verify(fit,rec,result):
    check_boot(fit/'pair/boot.img')
    report=json.loads((fit/'pair/pair.json').read_text())
    need((report['boot'],report['launcher'],report['module'],report['installer'],
          report['host']['image'],report['host']['kmi'])==
         (BOOT,PREVIOUS,MODULE,PARENT,FIT['IMAGE'],FIT['ABI']),'different base pair')
    kit=result/'installer'
    PREP['PAIR']['check'](kit)
    src=fit/'installer'
    need(sha(src/'SHA256SUMS')==PARENT and
         (kit/PROBE).read_text()==project((src/PROBE).read_text()) and
         (kit/'SHA256SUMS').read_text()==(src/'SHA256SUMS').read_text().replace(
             sha(src/PROBE),sha(kit/PROBE)), 'unexpected installer delta')
    check=LOCAL['check_pair'](rec/'image',result/'prepared')
    need(check['recovery']==REC,'different REC')
    parent=fit/'prepared'/('kit-'+PREVIOUS[:16]+'.tar.gz')
    new=result/'prepared'/check['archive']
    need(sha(parent)==report['kit'],'wrong base archive')
    old,ad=FIT['files'](parent)
    now,bd=FIT['files'](new)
    need(old['start.sh'][1]==PREVIOUS and old['modules/xnu.ko'][1]==MODULE and
         old.keys()==now.keys() and all(old[n][0]==now[n][0] for n in old) and
         {k for k in old if old[k]!=now[k]}=={'start.sh','sha256.installed','boot-probe.sh'},
         'unexpected runtime delta')
    need(bd['boot-probe.sh'].decode()==project(ad['boot-probe.sh'].decode(),MODULE),
         'different bound probe')
    for f,key in (('sha256.installed','boot-probe.sh'),('start.sh','sha256.installed')):
        need(ad[f].replace(old[key][1].encode(),now[key][1].encode())==bd[f],
             'changed '+f)
    return dict(schema='rec-fit-start-v1',boot=BOOT,notes=digest(NOTES),build_id=BUILD_ID,
                module=MODULE,installer=sha(kit/'SHA256SUMS'),launcher=now['start.sh'][1],
                archive=sha(new),runtime=check,guard=sha(HERE/'guard.sh.in'),
                builder=sha(Path(__file__)),verified_probe=now['boot-probe.sh'][1],deployed=False)


def prepare(stage,rec):
    kit=stage/'installer'
    inputs=OUT/'rec-join-1228/local-set'
    subprocess.run([sys.executable,'-IB',kit/'prepare.py','--rec-tune','--rec-all-cpus',
        '--rec-cache',kit/'rec-memory','--rec-state',ROOT/'private/independent-1227',
        '--firmware',inputs/'firmware','--output',stage/'prepared','--rec-guest',inputs/'guest',
        '--rec-inputs',inputs/'bridge',rec/'image',inputs/'pen',inputs/'scan',
        '--rec-wlan',OUT/'rec-wifi-return/guest','--rec-files','--rec-power',OUT/'rec-shift-1228/power',
        '--rec-switch',rec/'projection','--rec-desktop-wifi',rec/'guest',OUT/'rec-desklife-1228/ui'],
        check=True,cwd=ROOT)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('fit',type=Path)
    p.add_argument('rec',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--check',action='store_true')
    a=p.parse_args()
    fit,rec=a.fit.resolve(strict=True),a.rec.resolve(strict=True)
    dest=a.output.absolute()
    need(dest.resolve()==dest and dest.is_relative_to(OUT) and fit not in dest.parents and
         rec not in dest.parents and dest.parent.is_dir(),'use independent output below out/')
    if a.check:
        report=verify(fit,rec,dest)
        need(json.loads((dest/'pair.json').read_text())==report,'different pair receipt')
    else:
        need(not dest.exists() and not dest.is_symlink(),'new output only')
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            stage=Path(tmp)/'release'
            stage.mkdir(mode=0o700)
            derive(fit/'installer',stage/'installer')
            prepare(stage,rec)
            report=verify(fit,rec,stage)
            (stage/'pair.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
            PREP['RADIO']['publish'](stage,dest)
    print(json.dumps(report,sort_keys=True))


if __name__=='__main__':
    main()
