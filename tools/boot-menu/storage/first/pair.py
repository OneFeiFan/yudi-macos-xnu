#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline-only family installer and unsigned CPIO. No image signing, deployment or activation."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import struct
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
APP = runpy.run_path(str(HERE/'deliver.py'))
ROOT, need = APP['ROOT'], APP['need']
PANEL = 'rec/tools/boot-menu'
SWITCH = PANEL+'/wifi/switch/menu'
ARCHIVE = APP['PREFIX']+APP['ZIP']
CONTROL = APP['PREFIX']+APP['TOOL']
PINS = dict(installer='14dcfd58b36d9ea00d9174a9bee99ddbc6c036ecd955a7ac99a1d8b6df5aea98',
            image='917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83',
            image_table='56c0aa6b84fed6cc8ea19a54566845a3409a0301c712f498bb9538794db13c40',
            projection='3b9cdf220015d114d02683117a09fa2e6f3ba889a6fd00fcf00300f2cc42a31e',
            delivery='d21414e9f7deba88a0fdfb5a7652fa8d5b7458f08a9d6dbb69f811bf7e97496f')
NEW = {ARCHIVE: APP['LOCK']['archive'], CONTROL:'1fc4a591840aa6ff9e1c5462014ae196e51f92d237985b962d1ee703a8660e06'}


def digest(path):
    need(path.resolve() == path and stat.S_ISREG(path.lstat().st_mode), 'linked or special file')
    h = sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1048576), b''):
            h.update(block)
    return h.hexdigest()


def files(root):
    need(root.is_dir() and root.resolve() == root, 'invalid directory')
    result = set()
    for path in root.rglob('*'):
        need(not path.is_symlink(), 'linked input')
        if not path.is_dir():
            need(path.is_file(), 'special input')
            result.add(path.relative_to(root).as_posix())
    return result


def table(folder, exclude):
    return {n:digest(folder/n) for n in sorted(files(folder)-{exclude})}


def encode(data):
    return (json.dumps(data, indent=2, sort_keys=True)+'\n').encode()


def manifest(values):
    return ''.join(h+'  ./'+n+'\n' for n,h in sorted(values.items())).encode()


def replace(path, before, after):
    text = path.read_text()
    need(text.count(before)==1, 'rebase '+path.name)
    path.write_text(text.replace(before, after))


def project(base, projection, delta, dest, scratch):
    need(digest(base/'SHA256SUMS')==PINS['installer'] and
         digest(projection/'switch.json')==PINS['projection'] and
         digest(delta/'delivery.json')==PINS['delivery'], 'unpaired input generation')
    current = table(base,'SHA256SUMS')
    expected = {n:h for h,n in (row.split('  ./', 1) for row in (base/'SHA256SUMS').read_text().splitlines())}
    need(current==expected, 'different base installer')
    # All executable inputs below now come from this pinned inventory or the source tree.
    runpy.run_path(str(base/'prepare.py'))['verify'](base)
    original = runpy.run_path(str(base/SWITCH/'release.py'))['projection'](projection)
    need(files(projection)==set(original['files'])|{'switch.json'}, 'unexpected projection input')
    APP['verify'](base,delta,scratch)
    changes = json.loads((delta/'delivery.json').read_bytes())['changes']
    installer, target = dest/'installer',dest/'projection'
    shutil.copytree(base,installer)
    shutil.copytree(projection,target)
    for name, value in changes.items():
        src = delta/'installer'/name
        need(digest(src)==value, 'stale delivery')
        shutil.copyfile(src,installer/name)

    # Keep the old desktop, single-choice and rescan locks intact. Only this
    # family projection uses the eight-member archive.
    need(original['checks']['ZIP']==original['files'][ARCHIVE]==APP['LOCK']['parent'], 'unexpected ZIP')
    original['checks']['ZIP'] = original['files'][ARCHIVE] = NEW[ARCHIVE]
    shutil.copyfile(installer/'rec-files'/APP['ZIP'],target/ARCHIVE)
    (target/'switch.json').write_bytes(encode(original))
    family = installer/SWITCH/'family.lock.json'
    lock = json.loads(family.read_bytes())
    need(lock['projection']==PINS['projection'], 'wrong family')
    lock.update(archive=NEW[ARCHIVE],projection=digest(target/'switch.json'))
    family.write_bytes(encode(lock))
    api = installer/SWITCH/'release.py'
    replace(api, 'set(family)==set(delta) and',
            "set(family)==set(delta)|{'archive'} and family['archive']=='"+NEW[ARCHIVE]+"' and")
    replace(api, '    require(all(markers) and len(pages)==1',
            "    lock = select('launcher', ram[LAUNCH])\n    require(all(markers) and len(pages)==1")
    replace(installer/'prepare.py', "('onboard/kit.py', 'flow.h',",
            "('onboard/kit.py', 'onboard/WATCH.md', 'onboard/Yudi-Watch.command', 'onboard/delivery.lock.json', 'flow.h',")
    expected.update(changes)
    for n in ('prepare.py', SWITCH+'/release.py', SWITCH+'/family.lock.json'):
        expected[n] = digest(installer/n)
    need(table(installer,'SHA256SUMS')==expected, 'unexpected installer delta')
    (installer/'SHA256SUMS').write_bytes(manifest(expected))


def exact(stream, n):
    data=stream.read(n)
    need(len(data)==n, 'truncated newc')
    return data


def cpio(src, expected, *, dst=None, replacement=None):
    # Copy records as bytes, never extract a filename. Compare a second digest
    # excluding only the two lengths, bodies and body-alignment pads.
    frozen=sha256()
    seen=set()
    count=0
    while True:
        h=exact(src,110)
        need(h[:6]==b'070701', 'newc expected')
        length, namesize=(int(h[k:k+8],16) for k in (54,94))
        need(1<namesize<=4096 and length<=512*1024*1024, 'invalid entry size')
        raw=exact(src,namesize+(-(110+namesize)%4))
        need(raw[namesize-1]==0 and b'\0' not in raw[:namesize-1], 'invalid entry name')
        name=raw[:namesize-1].decode().removeprefix('./')
        count+=1
        if name in NEW:
            need(name not in seen, 'duplicate first fetch entry')
            seen.add(name)
            frozen.update(h[:54]+b'00000000'+h[62:]+raw)
            body=exact(src,length)
            need(sha256(body).hexdigest()==expected[name] and not any(exact(src,-length%4)), 'stale first fetch body')
            if dst:
                payload=replacement[name]
                need(sha256(payload).hexdigest()==NEW[name], 'wrong replacement')
                dst.write(h[:54]+('%08x'%len(payload)).encode()+h[62:]+raw)
                dst.write(payload)
                dst.write(b'\0'*(-len(payload)%4))
        else:
            frozen.update(h+raw)
            if dst:
                dst.write(h+raw)
            left=length+(-length%4)
            while left:
                block=exact(src,min(left,262144))
                left-=len(block)
                frozen.update(block)
                if dst:
                    dst.write(block)
        if name=='TRAILER!!!':
            need(seen==NEW.keys() and not length, 'incomplete archive')
            tail=src.read(4097)
            need(len(tail)<=4096 and not any(tail), 'unexpected trailer')
            if dst:
                dst.write(b'\0'*(-dst.tell()%256))
            return dict(entries=count, unmodified=frozen.hexdigest())


def rebuild(image, dest, old):
    installer=dest/'installer'
    contents={CONTROL:(installer/'rec-onboard'/APP['TOOL']).read_bytes(),
              ARCHIVE:(installer/'rec-files'/APP['ZIP']).read_bytes()}
    with (image/'recovery.img').open('rb') as stream, TemporaryFile(dir=dest) as packed:
        header=exact(stream,4096)
        length=struct.unpack_from('<I',header,12)[0]
        while length:
            part=exact(stream,min(length,262144))
            packed.write(part)
            length-=len(part)
        packed.seek(0)
        with subprocess.Popen(['lz4','-dc'],stdin=packed,stdout=subprocess.PIPE) as cmd:
            try:
                with (dest/'ramdisk.cpio').open('xb') as out:
                    result=cpio(cmd.stdout,old,dst=out,replacement=contents)
            finally:
                cmd.stdout.close()
            need(cmd.wait()==0,'incomplete decode')
    (dest/'ramdisk.sha256').write_text(''.join(h+'  '+name+'\n' for name,h in (old|NEW).items()))
    return result


def validate(folder):
    installer=folder/'installer'
    panel=installer/PANEL
    runpy.run_path(str(installer/'prepare.py'))['verify'](installer)
    first=runpy.run_path(str(panel/'files/onboard/kit.py'))['verify'](installer)
    api=runpy.run_path(str(panel/'rec-files.py'))
    file_record=api['verify'](installer)
    pair=runpy.run_path(str(panel/'input-pair.py'))
    switch=pair['switch_api']()
    projected=switch['projection'](folder/'projection')
    names=(*pair['RAM_FILES'],*pair['PICK_FILES'],pair['OFFER'],*pair['FIRST'])
    ram=pair['checksums'](folder/'ramdisk.sha256',names)
    with (folder/'ramdisk.cpio').open('rb') as src:
        profile=cpio(src,NEW)
        src.seek(0)
        body=pair['cpio_files'](src,names)
    need(ram=={n:sha256(data).hexdigest() for n,data in body.items()} and
         first['ram']==NEW=={n:ram[n] for n in NEW},'candidate ramdisk mismatch')
    xml=ET.fromstring(body[pair['THEME'][0]])
    binary=body['system/bin/recovery']
    joint=pair['joint_actions'](xml,binary,True)
    pair['first_actions'](xml,binary,body,True,joint)
    switch['actions'](xml,binary,ram,True)
    # Exercise the real binding checks with projected metadata only. Runtime
    # REC-INPUT is generated later from the actual KC, bridge, and signed image.
    choice=switch['select']('launcher',ram[switch['LAUNCH']])
    kc=projected['checks']['KC']
    desktop=runpy.run_path(str(panel/'power-wake/pair.py'))['desktop_lock'](kc)
    proof=dict(switch=choice,desktop=desktop,kc_sha256=kc,
               wifi=dict(mode='route-v2',files={'wpa_supplicant':projected['checks']['WPA']}),
               exchange={n:v for n,v in file_record.items() if n!='host'})
    hashes={'firmware/kc.bin':kc, switch['WPA']:projected['checks']['WPA']}
    hashes.update({'rec-wifi/'+n:h for n,h in file_record['station'].items()})
    need(api['binding'](proof,hashes,ram)=='single-selection-v1' and
         switch['binding'](proof,hashes,ram),'unpaired installer and switch')
    return profile


def receipt(folder,profile):
    return dict(schema='watch-first-ramdisk-v1', deployable=False, baseline=PINS,
                script=digest(HERE/'pair.py'), replacements=NEW,
                cpio=profile, outputs={n:digest(folder/n) for n in
                ('installer/SHA256SUMS','projection/switch.json','ramdisk.sha256','ramdisk.cpio')})


def build(installer,image,delta,output):
    paths=(installer,image,delta,output)
    need(all(path.is_relative_to(ROOT/'out') and path.resolve()==path for path in paths)
         and output.parent.is_dir() and not output.exists() and not output.is_symlink()
         and not any(output.is_relative_to(p) for p in paths[:3]), 'use a separate new directory in out/')
    need(digest(image/'SHA256SUMS')==PINS['image_table'] and digest(image/'recovery.img')==PINS['image'],
         'wrong recovery baseline')
    with TemporaryDirectory(dir=output.parent) as tmp:
        scratch=Path(tmp)
        dest=scratch/'candidate'
        dest.mkdir(mode=0o700)
        project(installer,image.parent/'projection',delta,dest,scratch)
        original=runpy.run_path(str(installer/PANEL/'input-pair.py'))
        identity,old=original['check_image'](image)
        need(identity==PINS['image'] and old[ARCHIVE]==APP['LOCK']['parent'] and
             old[CONTROL]==APP['OLD_CONTROLLER'],'unsupported source pair')
        profile=rebuild(image,dest,old)
        need(validate(dest)==profile,'unexpected ramdisk changes')
        (dest/'pair.json').write_bytes(encode(receipt(dest,profile)))
        need(not output.exists() and not output.is_symlink(),'output occupied')
        dest.rename(output)
    print('YUDI_CPIO_PAIR_OK',digest(output/'pair.json'),profile)


def check(folder, expected):
    need(folder.is_relative_to(ROOT/'out') and folder.resolve()==folder and
         digest(folder/'pair.json')==expected, 'verify using the saved receipt hash')
    saved=json.loads((folder/'pair.json').read_bytes())
    need(saved==receipt(folder,saved['cpio']), 'candidate hashes differ')
    # Verify the sealed installer inventory before loading any projected code.
    template=runpy.run_path(str(ROOT/'tools/prepare-kit.py'))
    template['verify'](folder/'installer')
    need(validate(folder)==saved['cpio'],'candidate CPIO mismatch')
    print('YUDI_CPIO_PAIR_CONFIRMED',expected)


if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    cmds=cli.add_subparsers(dest='action',required=True)
    stage=cmds.add_parser('build')
    for name in ('installer','image','delivery','output'):
        stage.add_argument(name,type=Path)
    verify=cmds.add_parser('check')
    verify.add_argument('folder',type=Path)
    verify.add_argument('receipt_sha256')
    args=cli.parse_args()
    if args.action=='build':
        build(*(p.absolute() for p in (args.installer,args.image,args.delivery,args.output)))
    else:
        check(args.folder.absolute(),args.receipt_sha256)
