#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the optional two-choice recovery and station. Only used by build tools."""
import hashlib
import json
from pathlib import Path
import shutil
import runpy
import sys

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[2]
LAUNCH = 'system/bin/yudi-recovery.sh'
THEME = 'twres/pages/reboot.xml'
ARCHIVE = 'system/bin/yudi-files/Yudi-Exchange.zip'
WPA = 'rec-wifi/wpa_supplicant'
XML = 'gui/theme/portrait_hdpi/pages/reboot.xml'


def require(value, reason):
    if not value:
        raise ValueError('Wi-Fi switch: '+reason)


def digest(path):
    require(path.resolve()==path.absolute() and path.is_file(), 'missing or linked '+path.name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def locked():
    return json.loads((HERE/'release.lock.json').read_bytes())


def profiles():
    base = locked()
    delta = json.loads((HERE/'rescan.lock.json').read_bytes())
    require(set(delta)=={'kc','launcher','projection','schema','station'}, 'unexpected rescan profile')
    family = json.loads((HERE/'family.lock.json').read_bytes())
    require(set(family)==set(delta) and family['station']==delta['station'],
            'unexpected family profile')
    return base, dict(base, **delta), dict(base, **family)


def select(field, value):
    matches = [p for p in profiles() if p[field]==value]
    require(len(matches)==1, 'unknown or ambiguous '+field)
    return matches[0]


def projection(folder):
    data = folder/'switch.json'
    lock = select('projection', digest(data))
    pin = 'paired.lock.json' if lock == locked() else 'rescan.lock.json'
    if lock['schema']=='two-open-family-v1':
        pin = 'family.lock.json'
    record = json.loads(data.read_bytes())
    require(record['runner']==digest(MENU/'yudi-recovery.sh') and
            record['desktop']==digest(MENU/'wifi/desktop'/pin) and
            record['checks']==dict(KC=lock['kc'],WPA=lock['station'],ZIP=lock['archive']) and
            record['files'][LAUNCH]==lock['launcher'] and record['files'][XML]==lock['theme'],
            'unexpected projection sources or runtime')
    for name,value in record['files'].items():
        require(digest(folder/name)==value,'changed '+name)
    return record


def overlay(folder, dest):
    record = projection(folder)
    for name,value in record['inputs'].items():
        require(digest(dest/'gui'/name)==value, 'wrong preceding menu '+name)
    require(digest(dest/'partitions.hpp')==record['files']['partitions.hpp'], 'partitions changed')
    # Apply the delta to the freshly reproduced base, never build by trusting a
    # prepatched GUI directory. Pin both source and destination of every edit.
    import subprocess
    subprocess.run(['patch','--batch','--forward','--fuzz=0','-p1','-i',
                    (folder/'menu.patch').resolve()],cwd=dest,check=True)
    for name in record['inputs']:
        rel='gui/'+name
        require(digest(dest/rel)==record['files'][rel], 'mismatched applied file '+name)
    shutil.copyfile(folder/'menu.patch',dest/'switch-menu.patch')


def launcher(folder, kit):
    """Replace one verified script in a new, unpublished recovery staging area."""
    require(kit.resolve()==kit and MENU.parents[1]/'out' in kit.parents and
            kit.name=='kit' and not (kit.parent/'recovery.img').exists() and
            not (kit.parent/'SHA256SUMS').exists(), 'expected an unsealed recovery kit')
    config = projection(folder)
    pair = runpy.run_path(str(MENU/'input-pair.py'))
    row = 'device/xiaomi/yudi/recovery/root/'+LAUNCH
    original = pair['kit_inputs'](kit)[row]
    require(original==config['runner'], 'different recovery launcher')
    data = (folder/LAUNCH).read_bytes()
    lock = select('kc', config['checks']['KC'])
    require(hashlib.sha256(data).hexdigest()==lock['launcher'], 'launcher changed')
    table = kit/'SHA256SUMS'
    line = f'{original}  {row}\n'
    contents = table.read_text()
    require(contents.count(line)==1, 'missing base launcher')
    (kit/row).write_bytes(data)
    table.write_text(contents.replace(line,lock['launcher']+'  '+row+'\n'))
    pair['kit_inputs'](kit, dual=lock['launcher'])


def actions(theme, executable, ram, enabled):
    lock = locked()
    tokens = ['switch_scan','switch_previous','switch_next','switch_confirm']
    labels = ['YUDI_SWITCH_FIRST','YUDI_SWITCH_ADDRESS','YUDI_WIFI_LABEL',
              'YUDI_WIFI_DETAIL','YUDI_SWITCH_DECISION']
    # Clang folds individual string comparisons into instructions. Check
    # all four actions in the XML and pin the exact linked ELF below.
    markers = [s in executable for s in (b'yudi_switch_review',b'switch-check',b'switch-run')]
    pages = theme.findall(".//page[@name='yudi_switch_review']")
    require(armed(ram)==enabled, 'launcher differs')
    if not enabled:
        require(not pages and not any(markers) and ram.get(THEME)!=lock['theme'],
                'missing two-choice launcher')
        return []
    require(all(markers) and len(pages)==1 and ram.get(THEME)==lock['theme'] and
            ram.get('system/bin/recovery')==lock['recovery'] and
            ram.get(ARCHIVE)==lock['archive'], 'incomplete two-choice display')
    page = pages[0]
    require([n.text for n in page.findall(".//action[@function='yudiHost']")]==tokens[1:] and
            [n.text for n in page.findall("slider/action[@function='yudiHost']")]==tokens[-1:] and
            [n.text for n in page.findall('text/text') if (n.text or '').startswith('YUDI_')]==labels,
            'two-choice prompts or confirmation differ')
    return tokens


def armed(ram):
    return any(ram.get(LAUNCH)==p['launcher'] for p in profiles())


def binding(receipt, hashes, ram):
    """Run only on the final pair, after normal WLAN, power and file checks."""
    lock = locked()
    if not armed(ram):
        require('switch' not in receipt and all(hashes.get(WPA)!=p['station'] for p in profiles()) and
                ram.get(THEME)!=lock['theme'] and ram.get('system/bin/recovery')!=lock['recovery'],
                'switch components on the ordinary path')
        return False
    lock = select('launcher', ram[LAUNCH])
    desktop = runpy.run_path(str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])
    require(receipt.get('switch')==lock and receipt.get('desktop')==desktop and
            receipt.get('kc_sha256')==hashes.get('firmware/kc.bin')==lock['kc']==desktop['kc_sha256'] and
            receipt.get('exchange',{}).get('finder')==ram.get(ARCHIVE)==lock['archive'] and
            receipt.get('wifi',{}).get('files',{}).get('wpa_supplicant')==hashes.get(WPA)==lock['station'] and
            ram.get(THEME)==lock['theme'] and ram.get('system/bin/recovery')==lock['recovery'],
            'incomplete switch pairing')
    return True


def stage(runtime, folder):
    """Replace only the previously verified station in prepare-kit's private directory."""
    ram = {name:h for h,name in (row.split('  /',1) for row in
                                (runtime/'REC-INPUT.sha256').read_text().splitlines())}
    require(armed(ram)==bool(folder), 'select --rec-switch only with its corresponding recovery')
    if not folder:
        return
    config = projection(folder)
    lock = select('launcher', ram[LAUNCH])
    require(lock['kc']==config['checks']['KC'], 'wrong projection for recovery')
    wlan = runpy.run_path(str(MENU/'rec-wlan.py'))
    files = runpy.run_path(str(MENU/'rec-files.py'))
    receipt = json.loads((runtime/'REC-INPUT.json').read_bytes())
    names = (*wlan['FILES'].values(),'firmware/kc.bin','bin/display-bridge','rec-wifi/guest.sh')
    hashes = {name:digest(runtime/name) for name in names}
    require('switch' not in receipt and hashes[WPA]==lock['original_station'],
            'unexpected station before switch')
    wlan['check_binding'](receipt,hashes)
    files['binding'](receipt,hashes,ram)
    shutil.copyfile(folder/WPA,runtime/WPA)
    hashes[WPA] = digest(runtime/WPA)
    receipt['switch'] = lock
    receipt['wifi']['files']['wpa_supplicant'] = hashes[WPA]
    wlan['check_binding'](receipt,hashes)
    binding(receipt,hashes,ram)
    wlan['RADIO']['save'](runtime,'REC-INPUT.json',receipt)
    print('REC ordered Wi-Fi pair verified, station',hashes[WPA][:12])


if __name__=='__main__':
    if len(sys.argv)!=4 or sys.argv[1] not in ('overlay','launcher'):
        raise SystemExit('usage: release.py overlay|launcher SWITCH_DIR DESTINATION')
    fn = overlay if sys.argv[1]=='overlay' else launcher
    fn(Path(sys.argv[2]),Path(sys.argv[3]))
