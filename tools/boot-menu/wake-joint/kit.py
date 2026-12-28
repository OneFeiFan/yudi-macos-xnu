#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline-only pairing of resumed input and WLAN. Keep boot and desktop unchanged."""
import argparse
from hashlib import sha256
import json
import mmap
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PARENT = HERE.parent/'wifi/return-path/kit.py'
if sha256(PARENT.read_bytes()).hexdigest() != 'da2a7f54b6eb087980a1dd0f6f3a039ea4ee9fa56e80fe4ebbe1fbac69ca8910':
    raise ValueError('unexpected parent builder')
PRE = runpy.run_path(str(PARENT))
NEXT, API, PANEL, LAUNCH, WPA, KC, OLD = (
    PRE[k] for k in ('NEXT', 'API', 'PANEL', 'LAUNCH', 'WPA', 'KC', 'ELF'))
pin, digest, swap, save, need = (PRE[k] for k in ('pin', 'digest', 'swap', 'save', 'need'))
BASE = PRE['OUT']/'final'
OUT = ROOT/'out/rec-wake-joint-1228'
RADIO = ROOT/'out/rec-workday-wifi-1228/station'
KEYS = ROOT/'out/rec-keyboard-day/build'
DISPLAY = Path('system/bin/yudi-native-display')
PREV_IMAGE = '775702c1a6fe515b9218c1412547070eae644f3fcae216edc8156ca8bf09a221'
PREV_KIT = '3b9cf4f7930a3b6764f85edd0e93d7ee86394c29b1c03cf9b3a3689db7d6c125'
PREV_INPUT = '574de2f953d3aef5b52fb9effaae5d08aafb6327dbf6930013431283ef39f776'
NATIVE = 'cc13d63aa85e13ad43952a9bf8f7b5ca5c80135b4ec0e2dd8201171202de6d21'
ELF = '04c7a4a3191df694d37b5138cb72dd09257fab5e456a8bdd59135b75a32c0e3c'
RECEIPT = 'aa219d64f0bbe702c2330ac9043e20e9b0cf833d1a6b7edd63e9b1de65e11b60'
CHORD = 'd59c9f5ee7c437e4c8fcfb9f9e091dec85b9b2cd3d9a37c54f9b5f4035e00111'


def imports(path):
    data = subprocess.check_output(['aarch64-linux-gnu-readelf', '-hdW', '--dyn-syms', path], text=True)
    need('AArch64' in data, 'wrong machine')
    return sorted(set(re.findall(r'NEEDED.*\[(.*?)\]', data))), set(re.findall(r'UND +(\S+)', data))


def inputs():
    pin(KEYS/'keyboard-day.json', CHORD)
    pin(KEYS/DISPLAY.name, NATIVE)
    keys = json.loads((KEYS/'keyboard-day.json').read_bytes())
    for name, h in keys['inputs'].items():
        pin(ROOT/name, h)
    expect = runpy.run_path(str(HERE.parent/'keyboard-day/stage.py'))['FLAGS']
    need(keys['previous'] == PREV_INPUT and keys['sha256'] == NATIVE and keys['flags'] == expect,
         'mismatched keyboard build')
    pin(RADIO/'station.json', RECEIPT)
    pin(RADIO/WPA.name, ELF)
    radio = json.loads((RADIO/'station.json').read_bytes())
    sources = runpy.run_path(str(HERE.parent/'wifi/workday/stage.py'))['inputs']()
    need(radio['previous'] == OLD and radio['previous_receipt'] == PRE['RECEIPT']
         and radio['elf'] == ELF and radio['source'] == sources and radio['deployed'] is False,
         'mismatched station build')
    old = imports(BASE/'projection'/WPA)
    need(imports(RADIO/WPA.name) == old, 'changed station ABI')
    return old[0]


def extend(text, lock):
    last = '    return base, dict(base, **delta), dict(base, **family), dict(base, **addition), dict(base, **seen), dict(base, **live)'
    text = swap(text, last, f"""    wake_file=HERE/'wake.lock.json'
    require(digest(wake_file)=='{lock}','changed wake station')
    wake=json.loads(wake_file.read_bytes())
    require(set(wake)==set(live) and wake['kc']==live['kc'] and wake['station']!=live['station'],
            'unsupported wake pairing')
{last}, dict(base, **wake)""")
    text = swap(text, "('two-open-menu-v1','two-open-path-v1')",
                "('two-open-menu-v1','two-open-path-v1','two-open-wake-v1')")
    # Stage and final verification must reject either direction of a partial update.
    select = "    lock = select('launcher', ram[LAUNCH])\n"
    need(text.count(select) == 2, 'changed selection sites')
    text = text.replace(select, select + '    check_wake_input(lock, ram)\n')
    return swap(text, 'def binding(receipt, hashes, ram):', f"""def check_wake_input(lock, ram):
    old, new = 'two-open-path-v1', 'two-open-wake-v1'
    if lock['schema'] in (old, new):
        expected = '{NATIVE}' if lock['schema']==new else '{PREV_INPUT}'
        require(ram.get('{DISPLAY}')==expected, 'incomplete switch pairing (input)')


def binding(receipt, hashes, ram):""")


def project(stage):
    source = BASE/'installer'
    pin(source/'SHA256SUMS', 'ad6af06700c60a70d87f5b7ab0bfcdc496371f65451e98765a99cc0cab11e9a6')
    pin(BASE/'image/recovery.img', PREV_IMAGE)
    pin(BASE/'image/SHA256SUMS', 'e427b372a13af7e9d956935ce421618668c36300132f0637be2256b51a74a7e6')
    pin(BASE/'image/kit/SHA256SUMS', PREV_KIT)
    pin(BASE/'projection/switch.json', '5a2633ca4352351765022d9a12da3f95e20ba1b2e1a410fbfb4fc22e6cd74556')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](source)
    power = runpy.run_path(str(source/PANEL/NEXT['POWER']))
    need(power['desktop_pair'](PRE['GUEST'], NEXT['APP'])['kc_sha256'] == KC, 'wrong desktop')
    prior = runpy.run_path(str(source/PANEL/NEXT['ROUTE']))
    cfg = prior['projection'](BASE/'projection')
    need(cfg['checks']['KC'] == KC and cfg['checks']['WPA'] == OLD, 'wrong baseline')
    libs = inputs()
    kit, out = stage/'installer', stage/'projection'
    shutil.copytree(source, kit)
    for name in cfg['files']:
        (out/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(BASE/'projection'/name, out/name)
    script = out/LAUNCH
    script.write_text(swap(script.read_text(), OLD, ELF))
    subprocess.run(['sh', '-n', script], check=True)
    shutil.copyfile(RADIO/WPA.name, out/WPA)
    pin(out/WPA, ELF)
    cfg['files'][str(WPA)] = cfg['checks']['WPA'] = ELF
    cfg['files'][str(LAUNCH)] = digest(script)
    save(out/'switch.json', cfg)
    release = kit/PANEL/NEXT['ROUTE']
    pin(release, '8c1d786e08f5c4465f48d0e22d3d1afa86f93e8b446d46a4943ecfbe71f067b4')
    lock = release.with_name('wake.lock.json')
    save(lock, dict(schema='two-open-wake-v1', station=ELF, kc=KC,
                    projection=digest(out/'switch.json'), launcher=digest(script)))
    release.write_text(extend(release.read_text(), digest(lock)))
    table = {n:h for h,n in (s.split('  ', 1) for s in (source/'SHA256SUMS').read_text().splitlines())}
    for path in (lock, release):
        table['./'+str(path.relative_to(kit))] = digest(path)
    (kit/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n' for n,h in sorted(table.items())))
    runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
    updated = runpy.run_path(str(release))
    need(updated['profiles']()[:-1] == prior['profiles']() and updated['projection'](out) == cfg and
         updated['projection'](BASE/'projection') == prior['projection'](BASE/'projection'),
         'changed previous selection')
    return runpy.run_path(str(kit/PANEL/'input-pair.py'))['check_image'], libs


def replace_member(data, name, old, new):
    need(old and new and len(old) == len(new), 'different CPIO length')
    pos = data.find(old)
    need(pos >= 0 and data.find(old, pos+1) < 0 and data.find(new) < 0, 'ambiguous CPIO payload')
    suffix = str(name).encode() + b'\0'
    suffix += b'\0' * (-(110 + len(suffix)) % 4)
    header = pos - len(suffix) - 110
    need(header >= 0 and header % 4 == 0 and data[header:header+6] == b'070701'
         and data[pos-len(suffix):pos] == suffix and int(data[header+54:header+62], 16) == len(old)
         and int(data[header+94:header+102], 16) == len(str(name).encode()) + 1,
         'wrong CPIO entry '+str(name))
    data[pos:pos+len(old)] = new


def ramdisk(stage, ram):
    original = BASE/'image'
    shutil.copytree(original/'kit', stage/'kit')
    shutil.copyfile(original/'ramdisk.sha256', stage/'ramdisk.sha256')
    cpio = stage/'ramdisk.cpio'
    with (original/'recovery.img').open('rb') as src, cpio.open('xb') as dst:
        header = src.read(4096)
        length = struct.unpack_from('<I', header, 12)[0]
        need(header[:8] == b'ANDROID!', 'bad recovery header')
        need(0 < length < (original/'recovery.img').stat().st_size, 'bad ramdisk length')
        subprocess.run(['lz4', '-dc'], input=src.read(length), stdout=dst, check=True)
    pin(cpio, '0badd9f28a9d7066c234839ab532ce78dc5d54e87274ec0f626c78065a35913a')
    pin(original/'kit'/API['DEVICE']/DISPLAY, PREV_INPUT)
    want = dict(ram)
    with cpio.open('r+b') as f, mmap.mmap(f.fileno(), 0) as data:
        for name, candidate in ((LAUNCH, stage/'projection'/LAUNCH), (DISPLAY, KEYS/DISPLAY.name)):
            file = stage/'kit'/API['DEVICE']/name
            prev = ram[str(name)]
            pin(file, prev)
            old, new = file.read_bytes(), candidate.read_bytes()
            if name == LAUNCH:
                need(swap(old, OLD.encode(), ELF.encode()) == new, 'wrong launcher')
            else:
                need(sha256(new).hexdigest() == NATIVE, 'wrong display input')
            replace_member(data, name, old, new)
            file.write_bytes(new)
            new_hash = digest(file)
            want[str(name)] = new_hash
            for table in (stage/'kit/SHA256SUMS', stage/'ramdisk.sha256'):
                table.write_text(swap(table.read_text(), prev, new_hash))
        data.flush()
    return want


def image(args, verify, stage, result):
    old, ram = verify(BASE/'image')
    need(old == PREV_IMAGE, 'recovery mismatch')
    want = ramdisk(stage, ram)
    script = API['FIRST']/'image.sh'
    pin(script, '73382ae3a54e52e6974a96dca15fdf27391e63e0ce04fcc96d4237d3951b3b55')
    program = script.read_text()
    for previous, now in (
        ('917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83', PREV_IMAGE),
        ('9eeca0d0f37f37fbad10d4a6b4e820dbf9c2877abfdcc9ee78507254eefbfb3c', PREV_KIT),
        ('670b545b19b6e283adc65fe73063c4ab59db85839667bb4e8279cdd7cd9c2ace', digest(stage/'ramdisk.cpio')),
        ('e6e872c50acbc3fea03ad8a2d6058a17cfb46ff5ca3d75aec3e719710d5d3635', digest(stage/'ramdisk.sha256')),
        ('0f8af97e85bb929ec9175c14d568290398f38caa1349e8c96c92cea513f60444', digest(stage/'installer/SHA256SUMS')),
        ('cp -R "$orig/kit"', 'cp -R "$candidate/kit"'),
        ('YUDI_WATCH_IMAGE_OK', 'YUDI_WAKE_IMAGE_OK')):
        program = swap(program, previous, now)
    subprocess.run(['bash', '-c', program, script, args.fox, args.objects,
                    BASE/'image', stage, result/'image'], check=True)
    sha, after = verify(result/'image')
    need(after == want, 'unexpected ramdisk changes')
    return dict(schema='rec-wake-joint-v1', preceding_recovery=old, recovery=sha,
                installer=digest(stage/'installer/SHA256SUMS'), ram_entries=len(ram),
                cpio=digest(stage/'ramdisk.cpio'), kc=KC, deployed=False, station=ELF,
                station_receipt=RECEIPT, keyboard_receipt=CHORD,
                changes={k: after[k] for k in ram if after[k] != ram[k]})


def build(args):
    out = args.output.absolute()
    need(out == out.resolve() and out.parent == OUT and not os.path.lexists(out),
         'use a new private output in '+str(OUT))
    OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        os.environ['TMPDIR'] = tempfile.tempdir = temp
        stage, result = Path(temp)/'stage', Path(temp)/'result'
        stage.mkdir()
        result.mkdir()
        verify, libs = project(stage)
        report = dict(image(args, verify, stage, result), needed=libs)
        for part in ('installer', 'projection'):
            (stage/part).rename(result/part)
        NEXT['prepare'](result, PRE['GUEST'])
        pair = runpy.run_path(str(result/'installer'/PANEL/'rec-local.py'))['check_pair']
        pair(result/'image', result/'prepared')
        archive, = (result/'prepared').glob('kit-*.tar.gz')
        report.update(archive=archive.name, archive_sha256=digest(archive))
        save(result/'build.json', report)
        need(not os.path.lexists(out), 'output occupied')
        result.rename(out)
    print(json.dumps(report, sort_keys=True))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fox', type=Path, default=ROOT/'../yudi-orangefox/orangefox_16')
    parser.add_argument('--objects', type=Path, default=ROOT/'out/fox-image-1227/candidate/objects')
    parser.add_argument('output', type=Path)
    build(parser.parse_args())
