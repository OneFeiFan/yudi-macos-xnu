#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair a single-use OrangeFox file picker with the WLAN station. No device I/O."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import stat
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
PICK = HERE/'files'
WLAN = runpy.run_path(str(HERE/'rec-wlan.py'))
RADIO = WLAN['RADIO']
sha, need = RADIO['digest'], RADIO['require']
PREFIX = 'system/bin/yudi-files/'
LIBS = ('ld-linux-aarch64.so.1','libc.so.6','libcrypto.so.3')
CONTROL = 'yudi-file-picked'
RAM = tuple(PREFIX+n for n in (*LIBS,CONTROL))
STATION = ('guest.sh','xnu-net')
GUEST = 'Yudi-Exchange.zip'
FORMAT = 'single-selection-v1'
SOURCES = ('pick.hpp','pick-ui.py','pick-net.h','pick-stage.py','build-pick.sh',
           'owner.h','flow.h','exchange.c','authorize.c','rec-files-route.patch','xnu-net-flow.patch')


CLIENT = 'YudiWiFiConfirm.app/Contents/'
EXEC = 'MacOS/YudiWiFiConfirm'
POWER = HERE/'power-wake/pair.py'


def finder(client=None):
    entries = {}
    for n in ('Exchange.command','choose.pl','README.md','LICENSE'):
        f = PICK/n if n!='LICENSE' else HERE.parents[1]/'LICENSE'
        sha(f)
        entries[n] = f.read_bytes()
    if client is not None:
        # Export only these two files from the pinned, previously built app.
        # Never enumerate or embed arbitrary local contents or receipts.
        lock = runpy.run_path(str(POWER))['desktop_client'](client)
        contents = client/CLIENT
        entries[CLIENT+'Info.plist'] = (contents/'Info.plist').read_bytes()
        entries[CLIENT+EXEC] = (contents/EXEC).read_bytes()
        need(hashlib.sha256(entries[CLIENT+EXEC]).hexdigest()==lock['executable'],
             'client changed during export')
        entries['README.md'] += (PICK/'onboard/desktop.md').read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(out,'w') as bundle:
        for n,data in entries.items():
            item = zipfile.ZipInfo('Yudi-Exchange/'+n)
            item.create_system = 3
            mode = 0o755 if n in ('Exchange.command',CLIENT+EXEC) else 0o644
            item.external_attr = (stat.S_IFREG | mode) << 16
            bundle.writestr(item,data,compress_type=zipfile.ZIP_STORED)
    data = out.getvalue()
    if client is not None:
        need(has_client(hashlib.sha256(data).hexdigest()), 'unexpected desktop client package')
    return data


def has_client(digest):
    """Recognize only the source archive or the exact, paired desktop build."""
    base = hashlib.sha256(finder()).hexdigest()
    if digest == base:
        return False
    pin = json.loads((PICK/'onboard/desktop.lock.json').read_text())
    need(pin['schema']=='finder-desktop-v1' and digest==pin['archive'] and
         pin['base']==base and pin['note']==sha(PICK/'onboard/desktop.md') and
         pin['desktop']==sha(HERE/'wifi/desktop/paired.lock.json'),
         'unrecognized Finder package or stale desktop inputs')
    return True


def sources():
    return {n:sha(PICK/n) for n in SOURCES} | {
        'rec-files.h':sha(HERE.parent/'installer/network/rec-files.h')}


def record(kit,path):
    run = kit/'rec-radio/station/run'
    return dict(schema=FORMAT, inputs=sources(), host=sha(kit/'rec-wlan/route-host.json'),
                ram={PREFIX+n:sha(run/n) for n in LIBS} | {PREFIX+CONTROL:sha(path/CONTROL)},
                station={n:sha(path/n) for n in STATION}, finder=sha(path/GUEST))


def verify(kit):
    path = kit/'rec-files'
    RADIO['exact'](path, (*STATION, CONTROL, GUEST, 'files.json'))
    data = record(kit,path)
    has_client(data['finder'])
    need(json.loads((path/'files.json').read_text()) == data, 'inconsistent file exchange components')
    net = (path/'xnu-net').read_bytes()
    script = (path/'guest.sh').read_text()
    need(all(t in net for t in (b'--file-flow\0',b'--rec-dns\0',b'/tmp/yudi-file-pick/owner')) and
         script.count('"$here/xnu-net"')==1 and script.count('--file-flow')==1 and
         '/tmp/yudi-file-pick/owner' in script, 'wrong single station')
    return data


def export(build,kit,client=None):
    RADIO['verify'](kit/'rec-radio',kit)
    WLAN['verify'](kit/'rec-wlan',kit)
    checked = {}
    for line in (build/'inputs.sha256').read_text().splitlines():
        digest,name = line.split('  ',1)
        file = Path(name).resolve(strict=True)
        need(file not in checked, 'duplicate build input')
        checked[file] = digest
    def match(path):
        digest = sha(path)
        need(checked.get(path.absolute())==digest, 'mismatched file build '+path.name)
        return digest
    for name in SOURCES:
        if name!='pick-ui.py':
            match(PICK/name)
    for f in (HERE/'wifi/xnu-net-route.patch',HERE/'wifi/guest.sh',
              HERE.parent/'installer/network/xnu_net.c', HERE.parent/'installer/network/rec-files.h'):
        match(f)
    run = kit/'rec-radio/station/run'
    for n in LIBS:
        need(match(build/'user'/n)==sha(run/n),'unmatched recovery library '+n)
    need(any(p.name=='RUN.sha256' and h==sha(run.parent/p.name) for p,h in checked.items()),
         'not built against this station')
    with tempfile.TemporaryDirectory(dir=kit.parent) as temp:
        out = Path(temp)/'rec-files'
        out.mkdir()
        for source,name in [(build/'user'/CONTROL,CONTROL),(build/'yudi-net-pick','xnu-net'),
                            (build/'guest.sh','guest.sh')]:
            expected = match(source)
            shutil.copyfile(source,out/name)
            need(sha(out/name)==expected,'file changed during export')
        (out/GUEST).write_bytes(finder(client))
        RADIO['save'](out,'files.json',record(kit,out))
        RADIO['publish'](out,kit/'rec-files')
    verify(kit)


def install(kit,root):
    data = verify(kit)
    dst = root/PREFIX
    dst.mkdir()
    dst.chmod(0o755)
    for name in (*LIBS,CONTROL):
        src = kit/('rec-files' if name==CONTROL else 'rec-radio/station/run')/name
        shutil.copyfile(src,dst/name)
        (dst/name).chmod(0o644 if name in LIBS[1:] else 0o755)
        need(sha(dst/name)==data['ram'][PREFIX+name], 'wrong recovery file '+name)


def binding(receipt, hashes, ram):
    value = _exchange(receipt,hashes,ram)
    if value != 'off' and has_client(receipt['exchange']['finder']):
        lock = runpy.run_path(str(POWER))['desktop_lock'](hashes.get('firmware/kc.bin'))
        need(receipt.get('desktop')==lock and
             receipt.get('kc_sha256')==hashes.get('firmware/kc.bin')==lock['kc_sha256'],
             'the bundled app requires its matching desktop Wi-Fi kernel')
    return value


def _exchange(receipt, hashes, ram):
    chosen = receipt.get('exchange')
    if not any(k in ram for k in RAM):
        need('exchange' not in receipt,'missing file recovery')
        return 'off'
    archive = ram.get(PREFIX+GUEST,hashlib.sha256(finder()).hexdigest())
    if has_client(archive):
        need(PREFIX+'yudi-file-first' in ram,'missing desktop download controller')
    need(all(k in ram for k in RAM) and all('rec-wifi/'+n in hashes for n in STATION) and
         isinstance(chosen,dict) and isinstance(receipt.get('wifi'),dict) and
         receipt['wifi'].get('mode')==WLAN['MODE'] and
         chosen==dict(schema=FORMAT,ram={k:ram[k] for k in RAM},
                      station={n:hashes['rec-wifi/'+n] for n in STATION},
                      finder=archive, inputs=sources()),
         'unpaired file session')
    return FORMAT


def stage(kit,runtime,enabled):
    data = (runtime/'REC-INPUT.sha256').read_text().splitlines()
    ram = {name:h for h,name in (row.split('  /',1) for row in data)}
    need(enabled==any(k in ram for k in RAM), 'select --rec-files with its own recovery only')
    if not enabled:
        return
    proof = verify(kit)
    need(all(ram.get(k)==v for k,v in proof['ram'].items()), 'file controller or libraries differ')
    meta = json.loads((runtime/'REC-INPUT.json').read_text())
    for name in STATION:
        dst = runtime/'rec-wifi'/name
        src = kit/('rec-wlan' if name=='xnu-net' else 'rec-radio/station/run')/name
        need(sha(dst)==sha(src), 'unexpected network predecessor')
        shutil.copyfile(kit/'rec-files'/name,dst)
        need(sha(dst)==proof['station'][name], 'file station copy failed')
    meta['exchange'] = {k:v for k,v in proof.items() if k!='host'}
    meta['wifi']['files']['xnu-net'] = proof['station']['xnu-net']
    hashes = {name:sha(runtime/name) for name in (*WLAN['FILES'].values(),'rec-wifi/guest.sh')}
    WLAN['check_binding'](meta,hashes)
    # The power stage installs the desktop KC next. Validate the final
    # client/KC combination in prepare-kit and in the independent pair check.
    _exchange(meta,hashes,ram)
    RADIO['save'](runtime,'REC-INPUT.json',meta)
    print('REC file selection paired with WLAN')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kit',type=Path)
    cli.add_argument('--desktop-client',type=Path,help='include the paired foreground Wi-Fi app')
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument('--build',type=Path)
    action.add_argument('--ramdisk',type=Path)
    a = cli.parse_args()
    if a.desktop_client and not a.build:
        cli.error('--desktop-client requires --build')
    try:
        if a.build:
            export(a.build.resolve(strict=True),a.kit.absolute(),a.desktop_client)
        else:
            install(a.kit.absolute(),a.ramdisk)
    except (ValueError,OSError,KeyError) as exc:
        cli.error(str(exc))
