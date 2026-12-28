#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build one offline 26B123 recovery and private runtime. Never activate either."""
from hashlib import sha256
import argparse
import json
import mmap
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[2]
ROOT = MENU.parents[1]
FIRST = MENU/'storage/first'
PANEL = Path('rec/tools/boot-menu')
LAUNCH = Path('system/bin/yudi-recovery.sh')
DEVICE = Path('device/xiaomi/yudi/recovery/root')
INSTALLER = '15635d2183fc4cad581acfc67f341b55f97964757c47082ccfb6ad292093f3f1'
FAMILY = '917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83'
MANIFEST = '56c0aa6b84fed6cc8ea19a54566845a3409a0301c712f498bb9538794db13c40'
OVERLAY = 'd003f0c6fa98070ff5aec98e078349ab552dabcab54bed8e241efe2d790036a7'
OLD_SCRIPT = '3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719'
NEW_SCRIPT = '0c3ee6a053b18b8fd596174f0a20e4f6020c3b017d517a7871177e9a33868944'
NEW_KC = '2da6c60fa8a5845152a3bf51e5d73bc26f2cb31f8d3f6054703dbde9d6fb090c'
BASE = ROOT/'out/rec-fki-end-1228/candidate'
ORIG = ROOT/'out/rec-airfix-1228/native/image'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    need(path.resolve() == path and path.is_file(), 'invalid file '+str(path))
    h = sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def pin(path, expected):
    need(digest(path) == expected, 'unexpected input '+str(path))


def write_sum(base, names):
    (base/'SHA256SUMS').write_text(''.join(digest(base/n)+'  '+n+'\n' for n in sorted(names)))


def single(data, old, new):
    need(data.count(old) == 1, 'missing or ambiguous projection')
    return data.replace(old, new)


def project(overlay, guest, app, stage):
    source = BASE/'installer'
    pin(source/'SHA256SUMS', INSTALLER)
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](source)
    pin(overlay/'proof.json', OVERLAY)
    proof = json.loads((overlay/'proof.json').read_bytes())
    update = overlay/'updates'/PANEL
    files = proof['files']
    need(not any(p.is_symlink() for p in update.rglob('*')) and
         {str(p.relative_to(update)) for p in update.rglob('*') if p.is_file()} == files.keys(),
         'unexpected changes to the overlay')
    for name, value in files.items():
        pin(update/name, value)
    installer = stage/'installer'
    shutil.copytree(source, installer)
    old = {name: h for h,name in (row.split('  ',1) for row in
                                  (source/'SHA256SUMS').read_text().splitlines())}
    for name, value in files.items():
        dst = installer/PANEL/name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(update/name, dst)
        old['./'+str(PANEL/name)] = value
    runpy.run_path(str(HERE/'native.py'))['update'](installer, old, pin, single)
    (installer/'SHA256SUMS').write_text(''.join(h+'  '+key+'\n' for key,h in sorted(old.items())))
    runpy.run_path(str(installer/'prepare.py'))['verify'](installer)
    panel = installer/PANEL
    switch = runpy.run_path(str(panel/'wifi/switch/menu/release.py'))
    selection = switch['projection'](overlay/'projection')
    power = runpy.run_path(str(panel/'power-wake/pair.py'))
    rec = power['desktop_pair'](guest, app)
    need(selection['checks']['KC'] == rec['kc_sha256'] == NEW_KC, 'wrong desktop version')
    return runpy.run_path(str(panel/'input-pair.py'))['check_image']


def ramdisk(stage, overlay, verify):
    pin(ORIG/'SHA256SUMS', MANIFEST)
    pin(ORIG/'recovery.img', FAMILY)
    original, ram = verify(ORIG)
    need(original == FAMILY and ram[str(LAUNCH)] == OLD_SCRIPT, 'wrong source image')
    old = ORIG/'kit'/DEVICE/LAUNCH
    new = overlay/'projection'/LAUNCH
    pin(new, NEW_SCRIPT)
    before, after = old.read_bytes(), new.read_bytes()
    kc = runpy.run_path(str(stage/'installer'/PANEL/'power-wake/pair.py'))['family_lock']()['kc_sha256']
    need(single(before, kc.encode(), NEW_KC.encode()) == after, 'unexpected launcher delta')
    shutil.copytree(ORIG/'kit', stage/'kit')
    shutil.copyfile(new, stage/'kit'/DEVICE/LAUNCH)
    for leaf in ('kit/SHA256SUMS', 'ramdisk.sha256'):
        (stage/leaf).write_text(single((ORIG/leaf).read_text(), OLD_SCRIPT, NEW_SCRIPT))
    # Both script revisions are pinned and exactly the same length. Replace a
    # single complete body and preserve every other byte, including CPIO metadata.
    with (ORIG/'recovery.img').open('rb') as src, tempfile.TemporaryFile(dir=stage) as lz:
        length = struct.unpack_from('<I', src.read(4096), 12)[0]
        while length:
            chunk = src.read(min(length, 1024*1024))
            need(chunk, 'truncated recovery')
            lz.write(chunk)
            length -= len(chunk)
        lz.seek(0)
        with (stage/'ramdisk.cpio').open('x+b') as dst:
            subprocess.run(['lz4','-dc'], stdin=lz, stdout=dst, check=True)
            with mmap.mmap(dst.fileno(), 0) as data:
                offset = data.find(before)
                need(offset >= 0 and data.find(before,offset+1) < 0 and data.find(after) < 0,
                     'ambiguous CPIO launcher')
                data[offset:offset+len(before)] = after
                data.flush()
    return ram


def image(fox, objects, stage, dest, verify, ram):
    # Reuse the pinned OrangeFox image builder and AVB checks. Project only
    # the new private inputs and the kit that contains the matching script.
    script = FIRST/'image.sh'
    pin(script, '73382ae3a54e52e6974a96dca15fdf27391e63e0ce04fcc96d4237d3951b3b55')
    program = script.read_text()
    for old, name in (
        ('670b545b19b6e283adc65fe73063c4ab59db85839667bb4e8279cdd7cd9c2ace','ramdisk.cpio'),
        ('e6e872c50acbc3fea03ad8a2d6058a17cfb46ff5ca3d75aec3e719710d5d3635','ramdisk.sha256'),
        ('0f8af97e85bb929ec9175c14d568290398f38caa1349e8c96c92cea513f60444','installer/SHA256SUMS')):
        program = single(program, old, digest(stage/name))
    program = single(program, 'cp -R "$orig/kit"', 'cp -R "$candidate/kit"')
    program = single(program, 'YUDI_WATCH_IMAGE_OK', 'YUDI_WIFI_ON_IMAGE_OK')
    subprocess.run(['bash','-c',program,script,fox,objects,ORIG,stage,dest], check=True)
    sha, updated = verify(dest)
    need(updated == dict(ram, **{str(LAUNCH): NEW_SCRIPT}), 'unexpected ramdisk delta')
    return dict(recovery=sha, cpio=digest(stage/'ramdisk.cpio'), ram_entries=len(ram),
                installer=digest(stage/'installer/SHA256SUMS'), changed_ram=[str(LAUNCH)],
                previous_image=FAMILY, kc=NEW_KC, deployed=False)


def build(args):
    out = args.output.absolute()
    need(out.resolve() == out and out.is_relative_to(ROOT/'out') and not os.path.lexists(out),
         'a new path in out/ is required')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        os.environ['TMPDIR'] = tmp
        tempfile.tempdir = tmp
        result = Path(tmp)/'result'
        result.mkdir()
        stage = Path(tmp)/'stage'
        stage.mkdir()
        verify = project(args.overlay, args.guest, args.app, stage)
        ram = ramdisk(stage,args.overlay,verify)
        if args.reuse_image:
            original = args.reuse_image.resolve(strict=True)
            pin(original/'SHA256SUMS', 'c2c6ca60ac3b6777d920196570cbd0dad1a0296e89ae5f1556ec770b0e3ff6e7')
            pin(stage/'ramdisk.cpio', '0fad911f1c7f72f8ab669b51d5ca3c5b9af524020a2a2bd1ba1163f2975192d9')
            need(not any(p.is_symlink() for p in original.rglob('*')), 'linked recovery')
            shutil.copytree(original, result/'image')
            sha, updated = verify(result/'image')
            need(updated == dict(ram, **{str(LAUNCH): NEW_SCRIPT}), 'unexpected ramdisk delta')
            info = dict(recovery=sha, cpio=digest(stage/'ramdisk.cpio'), ram_entries=len(ram),
                        installer=digest(stage/'installer/SHA256SUMS'), changed_ram=[str(LAUNCH)],
                        previous_image=FAMILY, kc=NEW_KC, deployed=False)
        else:
            info = image(args.fox, args.objects, stage, result/'image', verify, ram)
        need(info['recovery'] == 'f9120ebd69c263bb6a7513c31e48bf0b78dc6868477bab2d3b60a08cd6db2473',
             'unexpected recovery hash')
        (stage/'installer').rename(result/'installer')
        (result/'build.json').write_text(json.dumps(info,indent=2,sort_keys=True)+'\n')
        need(not os.path.lexists(out), 'output occupied')
        result.rename(out)
    print(json.dumps(info,sort_keys=True))


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for key, default in (
            ('fox','../yudi-orangefox/orangefox_16'),
            ('objects','out/fox-image-1227/candidate/objects'),
            ('overlay','out/rec-wifi-assoc/overlay'),
            ('guest','out/rec-wifi-assoc/guest'),
            ('app','out/rec-desklife-1228/ui')):
        cli.add_argument('--'+key,type=Path,default=ROOT/default)
    cli.add_argument('--reuse-image', type=Path, help='reuse the exact previously verified f9120ebd output')
    cli.add_argument('output',type=Path)
    args = cli.parse_args()
    for key in ('fox','objects','overlay','guest','app'):
        setattr(args,key,getattr(args,key).resolve(strict=True))
    build(args)
