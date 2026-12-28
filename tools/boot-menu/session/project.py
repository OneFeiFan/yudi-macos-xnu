#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the exact guarded menu, durable REC session and work-queue-first desktop."""
from pathlib import Path
import difflib
import json
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
B = runpy.run_path(str(HERE.parent/'complete/build.py'))
R = runpy.run_path(str(HERE/'receipt.py'))
UI = runpy.run_path(str(HERE/'relink.py'))
SAFE = R['SAFETY']
ROOT, OUT, WAKE, MENU, NEW, pin, sha, need = (B[k] for k in
    ('ROOT','OUT','WAKE','MENU','NEW','pin','sha','need'))
swap, save = WAKE['swap'], WAKE['save']
PREV = B['DEST']/'final/installer'
TESTED = B['DEST']/'family'
DST = OUT/'rec-session-safe-1228'
LINKED = DST/'guarded/link'
GUEST = OUT/'rec-wifi-init-1228/linked/guest'
WIFI = HERE.parent/'wifi/queue/init'
KC = 'e062e4ff19a3aef436ee04bff37dbb18e4def50e19502c5751e51e0b999048f7'
DESK = '7e8aff3cb82df648c360f5d4c2c5cc2697616c1553503ccef053374aee19b777'
SELECT = 'fc751b2e6d694a247401f2e15ead24c8203bf6d368f628139669dc316457ed6f'
OLD = WAKE['KC']
LAUNCH = 'system/bin/yudi-recovery.sh'
BIN = 'system/bin/recovery'
SEL = 'system/bin/yudi-select.sh'
W = 'wifi/switch/menu'
INIT = 'wifi/queue/init'
CHANGED = {BIN, SEL, LAUNCH}


def check_sources():
    pin(PREV/'SHA256SUMS','a60f764182855c1f9526e0457bd9dc523dbf700d7d9807c3d8156033990a5d20')
    pin(NEW/'image/recovery.img', B['REC'])
    pin(NEW/'image/SHA256SUMS','fcd66e8b74c5d0ee1837f8e667e11be7e631729a963100cc936ba8f639c65148')
    pin(TESTED/'prepared/kit-b547db4849179a97.tar.gz',
        '2d2acf1a8b6af1d9c829c63242f5e90ddb7a1cb8a0af207eda6177dcc87033f5')
    B['FIT']['check_boot'](B['BOOT'])
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](PREV)
    pin(WIFI/'check.py','70c036e237ea4205ea430e4aa4c15b1e4edcae4766e64c486133aa8de628e14e')
    pin(WIFI/'desktop.lock.json',DESK)
    pin(GUEST/'kc.bin',KC)
    lock = json.loads((WIFI/'desktop.lock.json').read_bytes())
    pin(GUEST/'menu.json',lock['receipt_sha256'])
    report = json.loads((GUEST/'menu.json').read_bytes())
    need(report['inputs']==runpy.run_path(str(WIFI/'link.py'))['inputs']() and
         report['menu_kc']==OLD and report['kc']==KC==lock['kc_sha256'], 'new KC source mismatch')
    record = json.loads((LINKED/'menu.json').read_bytes())
    need(record['schema']=='guarded-menu-v1' and record['previous']==UI['OLD'] and
         record['sources']==UI['inputs']() and record['generator']==sha(HERE/'relink.py'),
         'incorrect recovery relink receipt')
    for rel, value in record['inputs'].items():
        pin(ROOT/rel,value)
    pin(LINKED/'history/recovery',record['sha256'])
    return record


def projection(stage, record):
    folder = NEW/'projection'
    api = runpy.run_path(str(PREV/MENU/W/'release.py'))
    cfg = api['projection'](folder)
    dest = stage/'projection'
    for name in cfg['files']:
        (dest/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(folder/name,dest/name)
    h = UI['H']
    before = (folder/h).read_text()
    after = UI['header'](before)
    need((LINKED/'menu'/h).read_text()==after, 'source differs from linked GUI')
    (dest/h).write_text(after)
    pin(dest/h, record['header'])
    delta = ''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),'a/'+h,'b/'+h))
    patch = dest/'menu.patch'
    patch.write_text(patch.read_text()+delta)
    runner = dest/LAUNCH
    runner.write_text(swap(R['writer'](runner.read_text()),OLD,KC))
    subprocess.run(['sh','-n',runner],check=True)
    cfg['desktop'] = DESK
    cfg['checks']['KC'] = KC
    for name in (LAUNCH,h,'menu.patch'):
        cfg['files'][name] = sha(dest/name)
    save(dest/'switch.json',cfg)
    return dict(schema='two-open-init-v1', station=WAKE['ELF'], kc=KC, launcher=sha(runner),
                projection=sha(dest/'switch.json'), recovery=record['sha256'], selector=SELECT)


def switch_source(script, lock):
    last = '    return base, dict(base, **delta), dict(base, **family), dict(base, **addition), dict(base, **seen), dict(base, **live), dict(base, **wake)'
    script = swap(script,last, f"""    src=MENU/'wifi/queue/init/menu.lock.json'
    require(digest(src)=='{lock}', 'unexpected session lock')
    session=json.loads(src.read_bytes())
    require(session['station']==wake['station'] and session['kc']!=wake['kc'], 'wrong session pairing')
{last}, dict(base, **session)""")
    key = '    record = json.loads(data.read_bytes())'
    script = swap(script,key,"""    if lock['schema']=='two-open-init-v1':
        pin=MENU/'wifi/queue/init/desktop.lock.json'
"""+key)
    key = '    require(all(markers) and len(pages)==1'
    script = swap(script,key,"""    lock = select('launcher', ram[LAUNCH])
    check_wake_input(lock, ram)
"""+key)
    key = "    if lock['schema'] in (old, new):"
    return swap(script,key,"""    if lock['schema']=='two-open-init-v1':
        require(ram.get('system/bin/yudi-select.sh')==lock['selector'] and
                ram.get('system/bin/recovery')==lock['recovery'], 'unpaired recovery controls')
        new='two-open-init-v1'
"""+key)


def installer(stage, profile):
    kit = stage/'installer'
    shutil.copytree(PREV,kit)
    api = kit/MENU
    leaf = api/INIT
    leaf.mkdir()
    for name in ('check.py','desktop.lock.json'):
        shutil.copyfile(WIFI/name,leaf/name)
    save(leaf/'menu.lock.json',profile)
    route = api/W/'release.py'
    route.write_text(switch_source(route.read_text(),sha(leaf/'menu.lock.json')))
    power = api/'power-wake/pair.py'
    script = swap(power.read_text(), 'def desktop_lock(kc=None):',
                  "INIT=runpy.run_path(str(MENU/'wifi/queue/init/check.py'))\n\n\ndef desktop_lock(kc=None):")
    script = swap(script, "    if kc==SEEN[", "    if kc==INIT['lock']()['kc_sha256']: return INIT['desktop'](default)\n    if kc==SEEN[")
    script = swap(script, "        return SEEN['verify'](folder,app,globals())",
                  """        if sha(folder/'kc.bin')==INIT['lock']()['kc_sha256']:
            return INIT['verify'](folder,app,globals())
        return SEEN['verify'](folder,app,globals())""")
    power.write_text(swap(script,"SEEN['lock']()['kc_sha256']}.intersection(",
                          "SEEN['lock']()['kc_sha256'],INIT['lock']()['kc_sha256']}.intersection("))
    # Keep the previous native check for reading the old receipts. Only the
    # new init receipt can turn on the new KC, even with a valid older app.
    binder = kit/'device-launch/bind-candidate.py'
    script = swap(binder.read_text(), f"'{OLD}')", f"'{OLD}','{KC}')")
    start = script.index(f"        if required['firmware/kc.bin']=='{OLD}'")
    old = script[start:script.index('        elif native_on',start)]
    template = old.replace(OLD,KC).replace('desktop-menu-v1','desktop-init-v1')
    template = swap(template,'queue/next/desktop.lock.json','queue/init/desktop.lock.json')
    template = swap(template,sha(api/'wifi/queue/next/desktop.lock.json'),DESK)
    script = swap(script,old,template+old.replace('        if required','        elif required',1))
    binder.write_text(swap(script,"'desktop-on-v1','desktop-menu-v1')",
                           "'desktop-on-v1','desktop-menu-v1','desktop-init-v1')"))
    local = api/'rec-local.py'
    local.write_text(swap(local.read_text(),"native = {",f"native = {{'{KC}':'desktop-init-v1', "))
    selects = [kit/n for n in ('select-kit.sh','rec/tools/installer/select-kit.sh')]
    for target in selects:
        target.write_text(SAFE['selector'](target.read_text()))
        pin(target,SELECT)
    table = {n:h for h,n in (line.split('  ',1) for line in (PREV/'SHA256SUMS').read_text().splitlines())}
    for path in (binder, local, power, route, *selects, *leaf.iterdir()):
        table['./'+str(path.relative_to(kit))]=sha(path)
    (kit/'SHA256SUMS').write_text(''.join(h+'  '+n+'\n' for n,h in sorted(table.items())))
    runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
    switch = runpy.run_path(str(route))
    need(switch['projection'](stage/'projection')['checks']['KC']==KC, 'switch config drift')
    power_api = runpy.run_path(str(power))
    need(power_api['desktop_pair'](GUEST, WAKE['NEXT']['APP'])==power_api['desktop_lock'](KC),
         'desktop mismatch')
    return runpy.run_path(str(api/'input-pair.py'))['check_image']
