#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Package one previously linked WPA station with its exact desktop KC. No activation."""
import argparse
from hashlib import sha256
import json
import mmap
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
PARENT=HERE.parent/'queue/next/kit.py'
if sha256(PARENT.read_bytes()).hexdigest()!='0633f2cc3690072a0f70f7e97e1a0aa2461ab6031a233c5359e58cdc06eb6bbe':
    raise ValueError('unexpected preceding menu builder')
NEXT=runpy.run_path(str(PARENT))
API=NEXT['ON_KIT']
PANEL, pin, digest, swap, save, need, KC=(
    NEXT[k] for k in ('PANEL','pin','digest','swap','save','need','KC'))
LAUNCH=API['LAUNCH']
WPA=Path('rec-wifi/wpa_supplicant')
INPUT=runpy.run_path(str(HERE/'stage.py'))
OLD=INPUT['PREVIOUS']
ELF='4a497859eeb30613cb4802de53a762a98d0be2dabfbe9a66d181731fafc6cd9c'
RECEIPT='f1f24fac7f91b5003d5f604ea09799bb0bed0645af25d99f84f4d83117aa919a'
BASE=ROOT/'out/rec-wifi-next-1228/final'
GUEST=BASE.parent/'guest'
OUT=ROOT/'out/rec-wifi-path-1228'
PREV_IMAGE='97753597f0ca1010e805dc1d91f4c1e87b06f5f2ac5c35d517e8528c05dec4f6'
PREV_INSTALLER='113a5bbaab7249170fee70b695f70d4bf32bca486fdc1138ae1c936640ee2dc3'


def abi(original,binary,libs):
    def inspect(path):
        data=subprocess.check_output(['aarch64-linux-gnu-readelf','-hdW','--dyn-syms',path],text=True)
        need('AArch64' in data, 'wrong machine')
        return set(re.findall(r'NEEDED.*\[(.*?)\]',data)),set(re.findall(r'UND +(\S+)',data))
    oldlib,old=inspect(original)
    lib,new=inspect(binary)
    added={'feof@GLIBC_2.17','ferror@GLIBC_2.17'}
    need(oldlib==lib and new==old|added and new-old==added,'changed loader or imports')
    exports=subprocess.check_output(['aarch64-linux-gnu-readelf','--dyn-syms','-W',libs/'libc.so.6'],text=True)
    need(all(' '+s.replace('@','@@')+'\n' in exports for s in added),'missing libc symbol')
    return dict(added=sorted(added),needed=sorted(lib),libc=digest(libs/'libc.so.6'))


def project(stage,station):
    source=BASE/'installer'
    pin(source/'SHA256SUMS',PREV_INSTALLER)
    pin(BASE/'image/recovery.img',PREV_IMAGE)
    pin(BASE/'image/SHA256SUMS','b2e16eb2c878d7a3af61406832440a94a6cc5ff5b0ba117f3f2a5cdf6b6e443a')
    pin(station/'station.json',RECEIPT)
    pin(station/'wpa_supplicant',ELF)
    data=json.loads((station/'station.json').read_bytes())
    need(data['source']==INPUT['inputs']() and data['previous']==OLD and data['elf']==ELF
         and data['deployed'] is False, 'unpaired path sources')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](source)
    power=runpy.run_path(str(source/PANEL/NEXT['POWER']))
    need(power['desktop_pair'](GUEST,NEXT['APP'])['kc_sha256']==KC,'unexpected desktop')
    prior=runpy.run_path(str(source/PANEL/NEXT['ROUTE']))
    cfg=prior['projection'](BASE/'projection')
    need(cfg['checks']['KC']==KC and cfg['checks']['WPA']==OLD,'wrong parent profile')
    imports=abi(BASE/'projection'/WPA,station/'wpa_supplicant',source/'rec-radio/station/run')
    kit,out=stage/'installer',stage/'projection'
    shutil.copytree(source,kit)
    for name in cfg['files']:
        (out/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copy(BASE/'projection'/name,out/name)
    script=out/LAUNCH
    script.write_text(swap(script.read_text(),OLD,ELF))
    subprocess.run(['sh','-n',script],check=True)
    shutil.copyfile(station/'wpa_supplicant',out/WPA)
    pin(out/WPA,ELF)
    cfg['files'][str(WPA)]=cfg['checks']['WPA']=ELF
    cfg['files'][str(LAUNCH)]=digest(script)
    save(out/'switch.json',cfg)
    release=kit/PANEL/NEXT['ROUTE']
    lock=release.with_name('path.lock.json')
    save(lock,dict(schema='two-open-path-v1',station=ELF,kc=KC,
                   projection=digest(out/'switch.json'),launcher=digest(script)))
    text=release.read_text()
    before='    return base, dict(base, **delta), dict(base, **family), dict(base, **addition), dict(base, **seen)'
    text=swap(text,before,f"""    path=HERE/'path.lock.json'
    require(digest(path)=='{digest(lock)}','changed path station')
    live=json.loads(path.read_bytes())
    require(live['kc']==seen['kc'] and live['station']!=seen['station'] and
            set(live)==set(seen),'unsupported return path')
{before}, dict(base, **live)""")
    text=swap(text,"if lock['schema']=='two-open-menu-v1':",
              "if lock['schema'] in ('two-open-menu-v1','two-open-path-v1'):")
    # KC alone is deliberately no longer unique. Pin the whole projection.
    text=swap(text,"select('kc', config['checks']['KC'])","select('projection', digest(folder/'switch.json'))")
    text=swap(text,"require(lock['kc']==config['checks']['KC'], 'wrong projection for recovery')",
              """require(lock['projection']==digest(folder/'switch.json') and
            lock['kc']==config['checks']['KC'] and lock['station']==config['checks']['WPA'],
            'wrong projection for recovery')""")
    release.write_text(text)
    table={n:h for h,n in (s.split('  ',1) for s in (source/'SHA256SUMS').read_text().splitlines())}
    for path in (lock,release):
        table['./'+str(path.relative_to(kit))]=digest(path)
    (kit/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n' for n,h in sorted(table.items())))
    runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
    selected=runpy.run_path(str(release))
    need(selected['profiles']()[:-1]==prior['profiles']() and selected['projection'](out)==cfg
         and selected['projection'](BASE/'projection')==prior['projection'](BASE/'projection'),
         'previous selection changed')
    return runpy.run_path(str(kit/PANEL/'input-pair.py'))['check_image'],imports


def image(args,verify,stage,result):
    old,new=(p.joinpath('projection',LAUNCH) for p in (BASE,stage))
    _,checked=verify(BASE/'image')
    recipe=API['ramdisk'].__globals__
    recipe.update(NEW_KC=KC,NEW_SCRIPT=digest(old))
    # Reproduce and authenticate the exact preceding CPIO first.
    ram=API['ramdisk'](stage,BASE,verify)
    pin(stage/'ramdisk.cpio','719da70353281cd570f5e9ba334a65a0505216f407eaaa06712bb1f04d3749b5')
    need(checked==dict(ram,**{str(LAUNCH):digest(old)}),'different prior ramdisk')
    before,after=old.read_bytes(),new.read_bytes()
    need(swap(before,OLD.encode(),ELF.encode())==after,'unexpected launcher delta')
    with (stage/'ramdisk.cpio').open('r+b') as f, mmap.mmap(f.fileno(),0) as mm:
        pos=mm.find(before)
        need(pos>=0 and mm.find(before,pos+1)<0 and mm.find(after)<0,'ambiguous launcher')
        mm[pos:pos+len(before)]=after
        mm.flush()
    shutil.copyfile(new,stage/'kit'/API['DEVICE']/LAUNCH)
    for path in [stage/'kit/SHA256SUMS', stage/'ramdisk.sha256']:
        path.write_text(swap(path.read_text(),digest(old),digest(new)))
    recipe.update(NEW_SCRIPT=digest(new))
    info=API['image'](args.fox,args.objects,stage,result/'image',verify,checked)
    return dict(info, schema='rec-wifi-path-image-v1', preceding_recovery=PREV_IMAGE, launcher=digest(new),
                old_station=OLD,station=ELF,station_receipt=RECEIPT)


def build(args):
    out=args.output.absolute()
    need(out==out.resolve() and OUT in out.parents and not os.path.lexists(out),
         'require a new private folder')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        os.environ['TMPDIR']=tempfile.tempdir=temp
        work=Path(temp)
        stage,result=work/'stage',work/'result'
        stage.mkdir()
        result.mkdir()
        verify,imports=project(stage,args.station.absolute())
        report=dict(image(args,verify,stage,result),abi=imports)
        for part in ('installer','projection'):
            (stage/part).rename(result/part)
        save(result/'build.json',report)
        NEXT['prepare'](result,GUEST)
        need(not os.path.lexists(out),'output occupied')
        result.rename(out)
    print(json.dumps(report,sort_keys=True))


if __name__=='__main__':
    os.umask(0o077)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--fox',type=Path,default=ROOT/'../yudi-orangefox/orangefox_16')
    p.add_argument('--objects',type=Path,default=ROOT/'out/fox-image-1227/candidate/objects')
    p.add_argument('station',type=Path)
    p.add_argument('output',type=Path)
    build(p.parse_args())
