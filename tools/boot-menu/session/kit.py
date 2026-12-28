#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build and validate one unpublished yudi REC image and paired native runtime offline."""
from hashlib import sha256
from pathlib import Path
import os
import runpy
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
P = runpy.run_path(str(HERE/'project.py'))
ROOT, OUT, B, NEW, DST, MENU, LINKED, WAKE, TESTED, GUEST = (
    P[k] for k in ('ROOT','OUT','B','NEW','DST','MENU','LINKED','WAKE','TESTED','GUEST'))
BIN, SEL, LAUNCH, KC = (P[k] for k in ('BIN','SEL','LAUNCH','KC'))
need, sha, save, pin, swap = (P[k] for k in ('need','sha','save','pin','swap'))
SOURCE = NEW/'image'


def ramdisk(stage, original):
    """Reuse the newc reader while comparing the untouched archive, including metadata."""
    kit = stage/'kit'
    shutil.copytree(SOURCE/'kit',kit)
    overlay = kit/WAKE['API']['DEVICE']
    changes = {BIN:LINKED/'history/recovery', SEL:stage/'installer/select-kit.sh',
               LAUNCH:stage/'projection'/LAUNCH}
    targets = {name:sha(path) for name,path in changes.items()}
    need(set(targets)==P['CHANGED'] and all(targets[n]!=original[n] for n in targets),
         'wrong ramdisk changes')
    for n in (SEL, LAUNCH):
        pin(overlay/n,original[n])
        shutil.copyfile(changes[n],overlay/n)
        table=kit/'SHA256SUMS'
        table.write_text(swap(table.read_text(), original[n], targets[n]))
    table=stage/'ramdisk.sha256'
    table.write_text(''.join(h+'  '+n+'\n' for n,h in (original|targets).items()))
    src = HERE.parent/'storage/first/pair.py'
    pin(src,'ff579d450b5b6f02e189b8490387098473b22e90db90b6cd05afa1b86b4d90d2')
    cpio = runpy.run_path(str(src))['cpio']
    # Fresh, local module namespace. The reader's checked entry list is NEW.
    cpio.__globals__['NEW']=targets
    with (SOURCE/'recovery.img').open('rb') as stream, tempfile.TemporaryFile(dir=stage) as old:
        header=stream.read(4096)
        length=struct.unpack_from('<I',header,12)[0]
        need(header[:8]==b'ANDROID!' and 0<length<104857600-4096,'bad REC header')
        subprocess.run(['lz4','-dc'],input=stream.read(length),stdout=old,check=True)
        old.seek(0)
        need(sha256(old.read()).hexdigest()=='5e8c85ca91b5bca22ba1f0161ede58fc1d5bba894742320382961f7961f1e05a',
             'unexpected REC archive')
        old.seek(0)
        with (stage/'ramdisk.cpio').open('x+b') as new:
            proof=cpio(old,original,dst=new,replacement={n:p.read_bytes() for n,p in changes.items()})
            new.seek(0)
            need(cpio(new,targets)==proof,'unrelated ramdisk bytes changed')
    return targets,proof


def image(stage, result, verify):
    parent = runpy.run_path(str(P['PREV']/MENU/'input-pair.py'))['check_image']
    prior, members=parent(SOURCE)
    need(prior==B['REC'] and len(members)==18, 'wrong source recovery')
    targets,proof=ramdisk(stage,members)
    script=WAKE['API']['FIRST']/'image.sh'
    pin(script,'73382ae3a54e52e6974a96dca15fdf27391e63e0ce04fcc96d4237d3951b3b55')
    cmd=script.read_text()
    for old,new in (
        ('917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83',prior),
        ('9eeca0d0f37f37fbad10d4a6b4e820dbf9c2877abfdcc9ee78507254eefbfb3c',sha(SOURCE/'kit/SHA256SUMS')),
        ('670b545b19b6e283adc65fe73063c4ab59db85839667bb4e8279cdd7cd9c2ace',sha(stage/'ramdisk.cpio')),
        ('e6e872c50acbc3fea03ad8a2d6058a17cfb46ff5ca3d75aec3e719710d5d3635',sha(stage/'ramdisk.sha256')),
        ('0f8af97e85bb929ec9175c14d568290398f38caa1349e8c96c92cea513f60444',sha(stage/'installer/SHA256SUMS')),
        ('cp -R "$orig/kit"','cp -R "$candidate/kit"'),
        ('YUDI_WATCH_IMAGE_OK','YUDI_SESSION_IMAGE_OK')):
        cmd=swap(cmd,old,new)
    subprocess.run(['bash','-c',cmd,script, ROOT.parent/'yudi-orangefox/orangefox_16',
                    OUT/'fox-image-1227/candidate/objects',SOURCE,stage,result/'image'],check=True)
    new,after=verify(result/'image')
    need(after==members|targets, 'unexpected final ramdisk')
    return dict(recovery=new, previous=prior, changes=targets, cpio=sha(stage/'ramdisk.cpio'),
                installer=sha(stage/'installer/SHA256SUMS'), proof=proof, deployed=False)


def prepare(result,report):
    # Same disk, power bridge, application and memory policy as the booted family.
    shutil.copytree(TESTED/'power',result/'power')
    kit=result/'installer'
    B['prepare'](kit,result,rec=result,desktop=GUEST)
    match=runpy.run_path(str(kit/MENU/'rec-local.py'))['check_pair'](result/'image',result/'prepared')
    need(match['desktop']=='desktop-init-v1' and match['recovery']==report['recovery'],
         'wrong final desktop or image')
    archive=result/'prepared'/match['archive']
    files=B['FIT']['FIT']['files']
    before,baseline=files(TESTED/'prepared/kit-b547db4849179a97.tar.gz')
    now,data=files(archive)
    changed=sorted(k for k in now if now[k]!=before.get(k))
    need(now.keys()==before.keys() and set(changed)=={'firmware/kc.bin','boot-probe.sh','start.sh','sha256.installed',
         'REC-INPUT.json','REC-INPUT.sha256'},'unexpected guest change '+str(changed))
    for key,expected in (('modules/xnu.ko',B['FIT']['MODULE']),('firmware/kc.bin',KC),
                         ('bin/display-bridge',B['BRIDGE']),('rec-wifi/wpa_supplicant',WAKE['ELF'])):
        need(now[key][1]==expected,'mixed guest component '+key)
    pin(result/'prepared/select-kit.sh',P['SELECT'])
    original=runpy.run_path(str(HERE.parent/'complete/family.py'))['KC']
    need(data['boot-probe.sh']==swap(baseline['boot-probe.sh'],original.encode(),KC.encode()),
         'probe changed beyond KC digest')
    need(data['boot-probe.sh'].count(b'rec_wifi_native=1')==1,'missing native control')
    report.update(schema='yudi-session-v1', matched=match, archive=sha(archive),runtime_delta=changed,
                  boot=B['FIT']['BOOT'],launcher=now['start.sh'][1],selector=P['SELECT'],kc=KC)


def main():
    os.umask(0o077)
    target=DST/'candidate'
    need(DST.resolve()==DST and not os.path.lexists(target),'new private destination required')
    record=P['check_sources']()
    with tempfile.TemporaryDirectory(dir=DST) as tmp:
        os.environ['TMPDIR']=tempfile.tempdir=tmp
        result, stage=Path(tmp)/'result',Path(tmp)/'stage'
        result.mkdir()
        stage.mkdir()
        profile=P['projection'](stage,record)
        check=P['installer'](stage,profile)
        report=image(stage,result,check)
        for name in ('installer','projection'):
            (stage/name).rename(result/name)
        prepare(result,report)
        save(result/'build.json',report)
        need(not os.path.lexists(target),'destination changed')
        result.rename(target)
    print('YUDI_SESSION_PAIR_READY',report['recovery'],report['launcher'])


if __name__=='__main__':
    main()
