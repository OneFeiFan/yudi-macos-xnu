#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Derive a private 26B123 Wi-Fi menu pair from the sealed ON installer. No activation."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
ON = ROOT/'out/rec-wifi-on-kit/final'
SOURCE = ROOT/'out/rec-wifi-assoc/overlay/projection'
APP = ROOT/'out/rec-desklife-1228/ui'
ASSOC = HERE.parent/'assoc/kit.py'
if sha256(ASSOC.read_bytes()).hexdigest() != 'b95cde2dd1c64474c4b6435aef7ab64fba63ca41d2736e97d7eb4562fa9adc2b':
    raise ValueError('unexpected recovery builder')
ON_KIT = runpy.run_path(str(ASSOC))
PANEL, OLD_KC, pin, digest, need, swap = (
    ON_KIT[k] for k in ('PANEL', 'NEW_KC', 'pin', 'digest', 'need', 'single'))
OLD_INSTALLER = 'c6ffeb47abc18b8336612612d35b85b6922d37b1a64d909adbb0f7afa81eb802'
OLD_IMAGE = 'f9120ebd69c263bb6a7513c31e48bf0b78dc6868477bab2d3b60a08cd6db2473'
KC = '2ee97748d8a84378edb7e9dca4ccf3012b1883bc6309c09d62729bfb7d284f07'
RECEIPT = '3a3231d8fd22417e48b1dee0fd88350c0b54a4d817559121a99db30e50399a61'
ROUTE = 'wifi/switch/menu/release.py'
POWER = 'power-wake/pair.py'
LEAF = 'wifi/queue/next'


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True)+'\n')


def project(stage, guest):
    """Add one exact profile, retaining the previous complete pair for recovery."""
    source = ON/'installer'
    pin(source/'SHA256SUMS', OLD_INSTALLER)
    pin(ON/'image/SHA256SUMS', 'c2c6ca60ac3b6777d920196570cbd0dad1a0296e89ae5f1556ec770b0e3ff6e7')
    pin(ON/'image/recovery.img', OLD_IMAGE)
    pin(guest/'menu.json', RECEIPT)
    pin(guest/'kc.bin', KC)
    need(json.loads((guest/'menu.json').read_bytes())['inputs'] ==
         runpy.run_path(str(HERE/'link.py'))['inputs'](), 'linked source mismatch')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](source)
    base = runpy.run_path(str(source/PANEL/ROUTE))
    config = base['projection'](SOURCE)
    old = base['select']('projection', digest(SOURCE/'switch.json'))
    need(old['schema'] == 'two-open-on-v1' and old['kc'] == OLD_KC and
         old['launcher'] == ON_KIT['NEW_SCRIPT'], 'unexpected preceding selection')
    kit, projection = stage/'installer', stage/'projection'
    shutil.copytree(source, kit)
    api = kit/PANEL
    leaf = api/LEAF
    leaf.mkdir()
    # Preserve the full ON verifier, including the original ABI, UI and power checks.
    lock = leaf/'desktop.lock.json'
    save(lock, dict(schema='desktop-menu-v1', kc_sha256=KC, receipt_sha256=RECEIPT))
    checker = (api/'wifi/queue/assoc/check.py').read_text()
    checker = swap(checker, config['desktop'], digest(lock))
    checker = swap(checker, 'on.lock.json', 'desktop.lock.json')
    checker = checker.replace('on.json','menu.json').replace('desktop-on:', 'desktop-menu:')
    checker = swap(checker, "r['schema']=='rec-queue-on-v1'", f"""r['schema']=='rec-queue-menu-v1' and r['installed'] is False and
         r['on_kc']=='{OLD_KC}' and r['wcl']['slots']['setWCL_SCAN_REQ']==614 and
         r['wcl']['slots']['setWCL_ASSOCIATE']==615""")
    (leaf/'check.py').write_text(checker)
    for name in config['files']:
        (projection/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(SOURCE/name, projection/name)
    launch = base['LAUNCH']
    runner = projection/launch
    runner.write_text(swap(runner.read_text(), OLD_KC, KC))
    subprocess.run(['sh','-n',runner], check=True)
    config['checks']['KC'] = KC
    config['files'][launch] = digest(runner)
    config['desktop'] = digest(lock)
    save(projection/'switch.json', config)
    menu = leaf/'menu.lock.json'
    save(menu, dict(schema='two-open-menu-v1', station=old['station'], kc=KC,
                    launcher=digest(runner), projection=digest(projection/'switch.json')))
    text = swap((api/POWER).read_text(), 'def desktop_lock(kc=None):',
                "SEEN=runpy.run_path(str(MENU/'wifi/queue/next/check.py'))\n\n\ndef desktop_lock(kc=None):")
    text = swap(text,"    if kc==ON[", "    if kc==SEEN['lock']()['kc_sha256']: return SEEN['desktop'](default)\n    if kc==ON[")
    text = swap(text,"    if names == {'kc.bin','on.json'}:", """    if names == {'kc.bin','menu.json'}:
        return SEEN['verify'](folder,app,globals())
    if names == {'kc.bin','on.json'}:""")
    text = swap(text, "ON['lock']()['kc_sha256']}.intersection(",
                "ON['lock']()['kc_sha256'],SEEN['lock']()['kc_sha256']}.intersection(")
    (api/POWER).write_text(text)
    previous = '    return base, dict(base, **delta), dict(base, **family), dict(base, **addition)'
    text = swap((api/ROUTE).read_text(), previous, f"""    path=MENU/'wifi/queue/next/menu.lock.json'
    require(digest(path)=='{digest(menu)}','changed menu selection')
    seen=json.loads(path.read_bytes())
    require(seen['station']==addition['station'] and set(seen)==set(addition),'menu station drift')
{previous}, dict(base, **seen)""")
    text = swap(text, '    record = json.loads(data.read_bytes())', """    if lock['schema']=='two-open-menu-v1':
        pin=MENU/'wifi/queue/next/desktop.lock.json'
    record = json.loads(data.read_bytes())""")
    (api/ROUTE).write_text(text)
    binder = kit/'device-launch/bind-candidate.py'
    text = swap(binder.read_text(), f"== '{OLD_KC}'", f"in ('{OLD_KC}','{KC}')")
    text = swap(text, "if native_on or desktop.get('schema') == 'desktop-on-v1':",
                f"""if required['firmware/kc.bin']=='{KC}' or desktop.get('schema')=='desktop-menu-v1':
            pair = pin.with_name('paired.lock.json')
            pin = pin.parents[1]/'queue/next/desktop.lock.json'
            if (required['firmware/kc.bin']!='{KC}' or digest(pin)!='{digest(lock)}'
                    or digest(pair)!='f4d5f105efd2eb7efdc348cf933bbedbb2bf121a4b53d958bc99b31fb9a9b9c0'
                    or desktop != {{**json.loads(pair.read_text()), **json.loads(pin.read_text())}}):
                raise ValueError('Unexpected menu desktop receipt')
        elif native_on or desktop.get('schema') == 'desktop-on-v1':""")
    binder.write_text(swap(text,"'desktop-family-v1','desktop-on-v1')",
                           "'desktop-family-v1','desktop-on-v1','desktop-menu-v1')"))
    local = api/'rec-local.py'
    text = swap(local.read_text(), f"if receipt['kc_sha256'] == '{OLD_KC}':",
                f"""native = {{'{OLD_KC}':'desktop-on-v1', '{KC}':'desktop-menu-v1'}}
    if receipt['kc_sha256'] in native:""")
    local.write_text(swap(text, "== 'desktop-on-v1' and", "== native[receipt['kc_sha256']] and"))
    # All other entries must still match the exact hashes in the sealed installer.
    table = {n:h for h,n in (line.split('  ',1) for line in (source/'SHA256SUMS').read_text().splitlines())}
    for path in [binder, local, api/POWER, api/ROUTE, *leaf.iterdir()]:
        table['./'+str(path.relative_to(kit))] = digest(path)
    (kit/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n' for n,h in sorted(table.items())))
    runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
    selected = runpy.run_path(str(api/ROUTE))
    power = runpy.run_path(str(api/POWER))
    need(selected['profiles']()[:-1] == base['profiles']() and
         selected['projection'](projection) == config and
         power['desktop_pair'](guest, APP) == power['desktop_lock'](KC), 'unexpected projection')
    return runpy.run_path(str(api/'input-pair.py'))['check_image'], digest(runner)


def prepare(result, guest):
    kit = result/'installer'
    inputs = ROOT/'out/rec-join-1228/local-set'
    subprocess.run([sys.executable, '-IB', kit/'prepare.py', '--rec-tune','--rec-all-cpus',
        '--rec-cache',kit/'rec-memory','--rec-state',ROOT/'private/independent-1227',
        '--firmware',inputs/'firmware','--output',result/'prepared','--rec-guest',inputs/'guest',
        '--rec-inputs',inputs/'bridge',result/'image',inputs/'pen',inputs/'scan',
        '--rec-wlan',ROOT/'out/rec-wifi-return/guest','--rec-files','--rec-power',
        ROOT/'out/rec-shift-1228/power','--rec-switch',result/'projection',
        '--rec-desktop-wifi',guest,APP], check=True, cwd=ROOT)


def build(args):
    out = args.output.absolute()
    need(out == out.resolve() and ROOT/'out/rec-wifi-next-1228' in out.parents
         and not os.path.lexists(out), 'require a new private subdirectory')
    out.parent.mkdir(parents=True, exist_ok=True)
    guest = args.guest.absolute()
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        os.environ['TMPDIR'] = tempfile.tempdir = tmp
        stage = Path(tmp)/'stage'
        stage.mkdir()
        verify, script = project(stage, guest)
        # Use the original same-size launcher projection and image recipe. Cross-check
        # that this matches the sealed ON ramdisk except for the one KC argument.
        _, original = verify(ON/'image')
        recipe = ON_KIT['ramdisk'].__globals__
        recipe.update(NEW_KC=KC, NEW_SCRIPT=script)
        ram = ON_KIT['ramdisk'](stage, stage, verify)
        need(original == dict(ram, **{str(ON_KIT['LAUNCH']): ON_KIT['NEW_SCRIPT']}),
             'preceding ramdisk does not match the verified image family')
        result = Path(tmp)/'result'
        result.mkdir()
        report = ON_KIT['image'](args.fox, args.objects, stage, result/'image', verify, ram)
        report.update(preceding_recovery=OLD_IMAGE, preceding_kc=OLD_KC,
                      guest_receipt=RECEIPT, launcher=script, schema='rec-menu-image-v1')
        for name in ('installer','projection'):
            (stage/name).rename(result/name)
        save(result/'build.json', report)
        prepare(result, guest)
        need(not os.path.lexists(out), 'output occupied')
        result.rename(out)
    print(json.dumps(report, sort_keys=True))


if __name__=='__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fox', type=Path, default=ROOT/'../yudi-orangefox/orangefox_16')
    parser.add_argument('--objects', type=Path, default=ROOT/'out/fox-image-1227/candidate/objects')
    parser.add_argument('guest', type=Path)
    parser.add_argument('output', type=Path)
    build(parser.parse_args())
