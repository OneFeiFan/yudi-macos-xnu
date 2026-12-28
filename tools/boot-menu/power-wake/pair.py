#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bind a battery-capable bridge and input driver to the verified WIFI-15 pair."""
from pathlib import Path
import json
import runpy
import shutil

HERE = Path(__file__).resolve().parent
MENU = HERE.parent
ROOT = HERE.parents[2]
sha = runpy.run_path(str(MENU/'wifi/route-guest.py'))['sha']
RADIO = runpy.run_path(str(MENU/'rec-radio.py'))
need = RADIO['require']
KC, BRIDGE = 'firmware/kc.bin', 'bin/display-bridge'


def locked():
    return json.loads((HERE/'joint.lock.json').read_text())


def verify(kit, folder):
    lock = locked()
    need(folder.is_dir() and not folder.is_symlink() and
         {p.name for p in folder.iterdir()} == {'power.json','display-bridge','kc.bin'},
         'expected the complete power pair')
    for file,key in [('power.json','receipt_sha256'),('kc.bin','kc_sha256'),
                     ('display-bridge','bridge_sha256')]:
        need(sha(folder/file)==lock[key], 'power pair mismatch: '+file)
    r = json.loads((folder/'power.json').read_text())
    route = json.loads((MENU/'wifi/route-guest.lock.json').read_text())['wifi15']
    need(r['schema']==lock['schema'] and r['deployed'] is False and
         r['route']==route['kc_sha256']==lock['parent_route'] and
         r['paired_route']==route['receipt_sha256'] and r['pen']['pen_object']==lock['parent_pen'] and
         r['input']['object']==lock['power_object'] and r['input']['source']==lock['input_source'] and
         r['kc']==lock['kc_sha256'] and r['bridge']['bridge']==lock['bridge_sha256'] and
         r['kit']==sha(kit/'kernel/SHA256SUMS') and
         r['bridge']['runtime']==sha(kit/'host/yudi-host-runtime-linux-arm64.tar.gz') and
         r['bridge']['base']==sha(ROOT/'source/graphics/display-bridge/mac-anland-fixed-shared.c'),
         'power prerequisites differ')
    for base,table in [(HERE,r['power']), (ROOT,r['input']['base']), (ROOT,r['bridge']['inputs'])]:
        for name,value in table.items():
            need(sha(base/name)==value, 'changed power source: '+name)
    return r


def rescan_lock():
    return json.loads((MENU/'wifi/desktop/rescan.lock.json').read_text())


def family_lock():
    return json.loads((MENU/'wifi/desktop/family.lock.json').read_text())


def desktop_lock(kc=None):
    default = json.loads((MENU/'wifi/desktop/paired.lock.json').read_text())
    if kc is None or kc == default['kc_sha256']:
        return default
    patch = family_lock() if kc==family_lock()['kc_sha256'] else rescan_lock()
    need(set(patch)=={'schema','receipt_sha256','kc_sha256'} and patch['kc_sha256']==kc,
         'unrecognized desktop KC')
    return dict(default, **patch)


def desktop_pair(folder, app):
    """Confirm the exact offline WCL build and its separately supplied Mac companion."""
    base = locked()
    need(folder.is_dir() and not folder.is_symlink(), 'missing desktop pair')
    names = {p.name for p in folder.iterdir()}
    if names == {'kc.bin','family.json'}:
        lock = desktop_lock(family_lock()['kc_sha256'])
        need(sha(folder/'family.json')==lock['receipt_sha256'] and
             sha(folder/'kc.bin')==lock['kc_sha256'], 'unpaired family guest')
        r = json.loads((folder/'family.json').read_bytes())
        need(r['schema']=='rec-family-v1' and r['deployed'] is False and
             r['pinned']==desktop_client(app) and r['kc']==lock['kc_sha256'] and
             r['control']==rescan_lock()['kc_sha256'] and
             r['pinned']['parent_kc']==lock['parent_kc']==base['kc_sha256'] and
             r['unchanged_input']==base['power_object'] and r['station']==r['objects']['station-probe.o'] and
             r['abi']=={cls:dict(slots=count,mismatches=[]) for cls,count in
                        [('IO80211Controller',471),('IO80211InfraProtocol',684)]} and
             sha(MENU/'wifi/desktop/decision.h')==lock['decision'], 'incompatible family guest')
        return lock
    if names == {'switch.kc', 'switch.json'}:
        # Consume the exact independently linked guest build. No renaming it
        # into a v1 desktop pair, accepting arbitrary probe receipts or relinking.
        lock = desktop_lock(rescan_lock()['kc_sha256'])
        need(sha(folder/'switch.json')==lock['receipt_sha256'] and
             sha(folder/'switch.kc')==lock['kc_sha256'], 'unpaired rescan guest')
        r = json.loads((folder/'switch.json').read_bytes())
        need(r['schema']=='rec-switch-guest-probe-v1' and r['deployed'] is False and
             r['pinned']==desktop_client(app) and r['kc']==lock['kc_sha256'] and
             r['pinned']['parent_kc']==lock['parent_kc']==base['kc_sha256'] and
             r['unchanged_input']==base['power_object'] and
             r['station']==r['objects']['station-probe.o'] and
             sha(MENU/'wifi/desktop/decision.h')==lock['decision'], 'incompatible rescan guest')
        return lock
    lock = desktop_lock()
    need(names=={'desktop.json','kc.bin'} and
         sha(folder/'desktop.json')==lock['receipt_sha256'] and
         sha(folder/'kc.bin')==lock['kc_sha256'], 'wrong desktop wireless KC or receipt')
    r = json.loads((folder/'desktop.json').read_text())
    need(r['schema']==lock['schema'] and r['deployed'] is False and
         r['parent']==base['receipt_sha256'] and r['parent_kc']==lock['parent_kc']==base['kc_sha256'] and
         r['bridge']==base['bridge_sha256'] and r['power_object']==base['power_object'] and
         r['kc']==lock['kc_sha256'] and r['wifi15']==base['parent_route'] and
         r['inputs']['decision.h']==lock['decision']==sha(MENU/'wifi/desktop/decision.h'),
         'desktop network does not match the power and Wi-Fi base')
    return desktop_client(app)


def desktop_client(app):
    lock = desktop_lock()
    root = app/'YudiWiFiConfirm.app/Contents'
    need(all(p.is_dir() and not p.is_symlink() for p in (app,root.parent,root,root/'MacOS')) and
         sha(app/'ui.json')==lock['ui'], 'missing desktop confirmation client')
    ui = json.loads((app/'ui.json').read_text())
    need(sha(app/'build.json')==ui['build'], 'different client build')
    build = json.loads((app/'build.json').read_text())
    need(build['source']['decision.h']==ui['base']['decision.h']==lock['decision'] and
         ui['projected']==build['source']['Choice.m'] and sha(root/'Info.plist')==build['plist'] and
         sha(root/'MacOS/YudiWiFiConfirm')==lock['executable']==build['executable'],
         'incompatible confirmation client')
    return lock


def binding(receipt, hashes):
    lock = locked()
    active = lock['kc_sha256']
    if 'desktop' in receipt:
        desk = desktop_lock(hashes.get(KC))
        need('power' in receipt and receipt['desktop']==desk and desk['parent_kc']==active,
             'wrong foreground wireless receipt')
        active = desk['kc_sha256']
    else:
        need(not {desktop_lock()['kc_sha256'], rescan_lock()['kc_sha256'], family_lock()['kc_sha256']}.intersection(
                 (receipt.get('kc_sha256'), hashes.get(KC))),
             'foreground wireless receipt missing')
    if 'power' not in receipt:
        need(lock['kc_sha256'] not in (receipt.get('kc_sha256'), hashes.get(KC)) and
             lock['bridge_sha256'] not in (receipt.get('bridge_sha256'), hashes.get(BRIDGE)),
             'power pair missing receipt')
        return receipt['kc_sha256']
    need(receipt['power']==lock and 'wifi' in receipt and
         receipt.get('kc_sha256')==hashes.get(KC)==active and
         receipt.get('bridge_sha256')==hashes.get(BRIDGE)==lock['bridge_sha256'] and
         receipt.get('pen_object')==lock['power_object'] and
         receipt.get('input_build',{}).get('object')==lock['power_object'] and
         receipt['input_build'].get('source')==lock['input_source'] and
         receipt.get('diagnostic',{}).get('pen_object')==lock['parent_pen'],
         'power pair or input provenance mismatch')
    return lock['parent_route']


def stage(kit, runtime, folder, active, desktop=None):
    r = verify(kit,folder)
    lock = locked()
    wlan = runpy.run_path(str(MENU/'rec-wlan.py'))
    receipt = json.loads((runtime/'REC-INPUT.json').read_text())
    files = (*wlan['FILES'].values(), KC, BRIDGE)
    wlan['check_binding'](receipt,{path:sha(runtime/path) for path in files})
    need(active==receipt['kc_sha256']==sha(runtime/KC)==lock['parent_route'] and
         receipt['bridge_sha256']==sha(runtime/BRIDGE)==lock['parent_bridge'] and
         all(receipt.get(k)==v for k,v in r['pen'].items()) and
         receipt['wifi']['guest']==r['paired_route'], 'wrong predecessor for power pair')
    abi = runpy.run_path(str(MENU/'build-input-bridge.py'))['verify_abi']
    need(abi(runtime, folder/'display-bridge')==r['bridge']['dependencies'], 'power host ABI differs')
    # All writes go to the private, unpublished staging directory of prepare-kit.
    candidate = folder/'kc.bin'
    digest = lock['kc_sha256']
    if desktop:
        receipt['desktop'] = desktop_pair(*desktop)
        digest = receipt['desktop']['kc_sha256']
        candidate = desktop[0]/('switch.kc' if digest == rescan_lock()['kc_sha256'] else 'kc.bin')
    shutil.copyfile(candidate, runtime/KC)
    shutil.copyfile(folder/'display-bridge', runtime/BRIDGE)
    receipt['diagnostic'].update({name:receipt.pop(name) for name in r['pen']})
    receipt.update(power=lock, input_build=r['input'], pen_object=lock['power_object'],
                   bridge_sha256=lock['bridge_sha256'], kc_sha256=digest)
    wlan['check_binding'](receipt,{path:sha(runtime/path) for path in files})
    RADIO['save'](runtime,'REC-INPUT.json',receipt)
    print('REC power and WLAN paired, KC',digest[:12])
    return digest
