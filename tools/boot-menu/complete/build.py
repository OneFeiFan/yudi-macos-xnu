#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare intermediate inputs for family.py. Do not deploy this stage. Never touch a device or edit an input."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = ROOT/'out'
WAKE = runpy.run_path(str(HERE.parent/'wake-joint/kit.py'))
FIT = runpy.run_path(str(HERE.parent/'memory/fit/start/kit.py'))
need, pin, sha = [WAKE[k] for k in ('need', 'pin', 'digest')]
MENU = WAKE['PANEL']
NEW = OUT/'rec-wake-joint-1228/final'
MEM = OUT/'rec-fit-start-1228/final'
PWR = OUT/'rec-workday-power-1228/delta'
BOOT = OUT/'rec-memory-fit-1228/pair/boot.img'
BASE = OUT/'rec-fki-timing-1228/paired/prepared/kit-1b570cd7e1852319.tar.gz'
DEST = OUT/'rec-complete-1228'
REC = '5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901'
OLD = 'd7847c4675536e262f1dc2e4cfa2413de49fd75f41a2e346c27474e6678035e8'
BRIDGE = '177d2812ea4cf6285d2f090a90bfa9c61e06c1a309f1221781221975c73dc1ec'
SOURCES = ('modules/Module.symvers', 'rec-radio/modules/host.json', 'rec-radio/radio.json',
           'rec-wlan/route-host.json', 'rec-wlan/xnu.ko', 'rec-files/files.json',
           'rec-onboard/onboard.json', 'device-launch/boot-probe.sh')


def project(folder):
    FIT['check_boot'](BOOT)
    pin(BASE, OLD)
    pin(NEW/'image/recovery.img', REC)
    pin(NEW/'installer/SHA256SUMS', 'e99f544cc7cca21f508ab3e06d1f2dad16bb9930ae7966daf61feff9aad84fe0')
    pin(MEM/'installer/SHA256SUMS', 'd8deced07f8e612e1c2303588ed5b83012f00719f480cc33f09f3d903526fae3')
    pin(PWR/'check.json', '4df8175aef918e9fe5ba51864a0bfc9c7614dbcc36c7f8e816d9aede80880745')
    power = json.loads((PWR/'check.json').read_bytes())
    verify = runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify']
    for kit in (NEW/'installer', MEM/'installer'):
        verify(kit)
    dest = folder/'installer'
    shutil.copytree(NEW/'installer', dest)
    probe = FIT['PROBE']
    need(FIT['project']((dest/probe).read_text()) == (MEM/'installer'/probe).read_text(),
         'guard cannot be transplanted')
    for name in SOURCES:
        shutil.copyfile(MEM/'installer'/name, dest/name)
    pin(dest/'rec-wlan/xnu.ko', FIT['MODULE'])
    pin(dest/'modules/Module.symvers', FIT['FIT']['ABI'])
    files = {'host.h':power['host'], 'joint.lock.json':power['lock']}
    for name, value in files.items():
        rel = MENU/'power-wake'/name
        pin(PWR/rel, value)
        shutil.copyfile(PWR/rel, dest/rel)
    table = dest/'SHA256SUMS'
    records = []
    changes = set()
    for row in table.read_text().splitlines():
        before, name = row.split('  ', 1)
        after = sha(dest/name)
        if before != after:
            changes.add(Path(name))
        records.append(after+'  '+name+'\n')
    need(changes == set(map(Path,SOURCES)) | {MENU/'power-wake'/n for n in files},
         'unexpected installer delta '+str(changes))
    table.write_text(''.join(records))
    verify(dest)
    source = folder/'power'
    source.mkdir()
    for name in ('display-bridge','power.json'):
        shutil.copy(PWR/'power'/name, source/name)
    shutil.copy(OUT/'rec-shift-1228/power/kc.bin', source/'kc.bin')
    pin(source/'display-bridge', BRIDGE)
    pin(source/'power.json', power['power'])
    pin(source/'kc.bin', power['base_kc'])
    pair = runpy.run_path(str(dest/MENU/'power-wake/pair.py'))
    pair['verify'](dest, source)
    need(pair['desktop_pair'](WAKE['PRE']['GUEST'], WAKE['NEXT']['APP'])['kc_sha256']==WAKE['KC'],
         'unexpected desktop')
    return dest


def prepare(dest, work, *, rec=NEW, desktop=None):
    if desktop is None:
        desktop = WAKE['PRE']['GUEST']
    inputs = OUT/'rec-join-1228/local-set'
    subprocess.run([sys.executable, '-IB', dest/'prepare.py','--rec-tune','--rec-all-cpus',
        '--rec-cache',dest/'rec-memory','--rec-state',ROOT/'private/independent-1227',
        '--firmware',inputs/'firmware','--output',work/'prepared','--rec-guest',inputs/'guest',
        '--rec-inputs',inputs/'bridge',rec/'image',inputs/'pen',inputs/'scan',
        '--rec-wlan',OUT/'rec-wifi-return/guest','--rec-files','--rec-power',work/'power',
        '--rec-switch',rec/'projection','--rec-desktop-wifi',desktop,WAKE['NEXT']['APP']],
        check=True,cwd=ROOT)


def audit(work):
    dest = work/'installer'
    match = runpy.run_path(str(dest/MENU/'rec-local.py'))['check_pair'](NEW/'image', work/'prepared')
    need(match['recovery']==REC and match['desktop']=='desktop-menu-v1', 'wrong image or desktop')
    path = work/'prepared'/match['archive']
    files = FIT['FIT']['files']
    current, detail = files(path)
    before, _ = files(BASE)
    other, _ = files(NEW/'prepared/kit-ed83a6da336394a3.tar.gz')
    affected = {name for name in current if current[name]!=other[name]}
    need(current.keys()==before.keys()==other.keys() and affected=={
        'boot-probe.sh','bin/display-bridge','modules/xnu.ko','REC-INPUT.json',
        'sha256.installed','start.sh'}, 'runtime delta '+str(sorted(affected)))
    for key, value in (('modules/xnu.ko', FIT['MODULE']), ('bin/display-bridge', BRIDGE),
                       ('firmware/kc.bin', WAKE['KC']), ('rec-wifi/wpa_supplicant',WAKE['ELF'])):
        need(current[key][1]==value, 'unexpected '+key)
    probe = detail['boot-probe.sh']
    need(FIT['guard']().replace('@MODULE_SHA@',FIT['MODULE']).encode() in probe and
         probe.count(b'rec_wifi_native=1')==1, 'boot probe mismatch')
    pin(ROOT/'tools/device-launch/fki-budget.sh', sha(dest/'device-launch/fki-budget.sh'))
    pin(HERE.parent/'rec-memory.py', sha(dest/MENU/'rec-memory.py'))
    need(runpy.run_path(str(HERE.parent/'rec-memory.py'))['boot_profile'](path)[1]==8, 'wrong vCPU count')
    delta = sorted(name for name in current if current[name]!=before[name])
    need(not set(delta) & {'WORK-DISK','GRAPHICS','MACOS-BUILD','guest/yudi-payload.img',
                           'firmware/trustcache.bin'},'in-place transition unavailable')
    return dict(schema='rec-complete-v1', boot=sha(BOOT), kernel_notes=FIT['digest'](FIT['NOTES']),
                matched=match, archive=sha(path), installer=sha(dest/'SHA256SUMS'),
                launcher=current['start.sh'][1], from_device=delta,
                from_wake=sorted(affected), cores=8, module=FIT['MODULE'], bridge=BRIDGE,
                station=WAKE['ELF'], kc=WAKE['KC'], input=WAKE['NATIVE'])


def main():
    os.umask(0o077)
    target = DEST/'final'
    need(not os.path.lexists(target) and DEST.resolve()==DEST,'new native output required')
    DEST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DEST) as tmp:
        os.environ['TMPDIR'] = tempfile.tempdir = tmp
        work = Path(tmp)/'package'
        work.mkdir()
        dest = project(work)
        prepare(dest,work)
        receipt = audit(work)
        WAKE['save'](work/'bundle.json',receipt)
        need(not os.path.lexists(target),'occupied output')
        work.rename(target)
        print('Integration input only, do not deploy (early fault):',receipt['matched']['archive'], receipt['from_device'])


if __name__ == '__main__':
    main()
