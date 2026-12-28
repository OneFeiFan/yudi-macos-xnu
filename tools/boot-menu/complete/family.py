#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bind only the proven family KC to the ordinary REC launch. No ordered hotspot switch."""
import json
import os
from pathlib import Path
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE/'build.py'))
OUT, DEST, pin, sha, need = (BASE[n] for n in ('OUT','DEST','pin','sha','need'))
family = OUT/'rec-airfix-1228/native/guest'
KC = '65cd6ba2429d4c73fc7c0a6246996bf7c190d490e63325ad27c790745e3a4097'
FIRST = DEST/'final'
swap = BASE['WAKE']['swap']


def project(target):
    kit = target/'installer'
    pin(FIRST/'installer/SHA256SUMS','a60f764182855c1f9526e0457bd9dc523dbf700d7d9807c3d8156033990a5d20')
    BASE['FIT']['check_boot'](BASE['BOOT'])
    pin(BASE['NEW']/'image/recovery.img',BASE['REC'])
    pin(family/'kc.bin',KC)
    shutil.copytree(FIRST/'installer',kit)
    shutil.copytree(FIRST/'power',target/'power')
    source = kit/BASE['MENU']/'wifi/switch/menu/release.py'
    old = sha(source)
    need(old == 'dc5b446fd8ddd06fc448321867848ad327592bb443ffa69b3c14793150c16b6d','wrong menu')
    patch = f'''def ordinary(lock):
    # The REC launcher independently checks the original KC on switch-run.
    # Its ordinary run accepts only the tested family KC in this projection.
    if lock['schema']!='two-open-wake-v1':
        return lock
    require(lock['kc']=='{BASE['WAKE']['KC']}' and
            lock['station']=='{BASE['WAKE']['ELF']}', 'different parent switch')
    return dict(lock, schema='wake-family-ordinary-v1', kc='{KC}')


'''
    code = swap(source.read_text(), 'def binding(receipt, hashes, ram):',
                patch+'def binding(receipt, hashes, ram):')
    code = swap(code, "    desktop = runpy.run_path(str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])",
                """    lock = ordinary(lock)
    desktop = runpy.run_path(str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])""")
    code = swap(code,"    receipt['switch'] = lock","    receipt['switch'] = ordinary(lock)")
    code = swap(code,"    print('REC ordered Wi-Fi pair verified, station',hashes[WPA][:12])",
                "    print('REC ordinary family launch, station',hashes[WPA][:12])")
    source.write_text(code)
    manifest = kit/'SHA256SUMS'
    manifest.write_text(swap(manifest.read_text(),old,sha(source)))
    runpy.run_path(str(BASE['ROOT']/'tools/prepare-kit.py'))['verify'](kit)
    return kit


def run():
    os.umask(0o077)
    out = DEST/'family'
    need(not os.path.lexists(out) and DEST==DEST.resolve(),'require new output')
    with tempfile.TemporaryDirectory(dir=DEST) as temp:
        os.environ['TMPDIR'] = tempfile.tempdir = temp
        work = Path(temp)/'package'
        work.mkdir()
        kit = project(work)
        BASE['WAKE']['PRE']['GUEST'] = family
        BASE['prepare'](kit,work)
        match = runpy.run_path(str(kit/BASE['MENU']/'rec-local.py'))['check_pair'](
            BASE['NEW']/'image',work/'prepared')
        need(match['desktop']=='desktop-family-v1' and match['recovery']==BASE['REC'],'incorrect family pair')
        arc = work/'prepared'/match['archive']
        files = BASE['FIT']['FIT']['files']
        prior,_ = files(FIRST/'prepared/kit-710b9aac16e6eaa8.tar.gz')
        new, detail = files(arc)
        diff = sorted(n for n in prior if new[n]!=prior[n])
        need(new.keys()==prior.keys() and set(diff)=={'boot-probe.sh','firmware/kc.bin',
             'REC-INPUT.json','sha256.installed','start.sh'},'unexpected change '+str(diff))
        need(new['firmware/kc.bin'][1]==KC and new['modules/xnu.ko'][1]==BASE['FIT']['MODULE']
             and new['bin/display-bridge'][1]==BASE['BRIDGE'] and
             new['rec-wifi/wpa_supplicant'][1]==BASE['WAKE']['ELF'], 'mixed matched package')
        record=json.loads(detail['REC-INPUT.json'])
        need(record['switch']['schema']=='wake-family-ordinary-v1' and
             record['switch']['kc']==KC, 'switch not disabled')
        receipt = dict(schema='rec-wake-family-v1', matched=match, archive=sha(arc),installer=sha(kit/'SHA256SUMS'),
                       launcher=new['start.sh'][1], kc=KC, boot=BASE['FIT']['BOOT'], module=BASE['FIT']['MODULE'],
                       changes=diff, ordered=False)
        BASE['WAKE']['save'](work/'bundle.json',receipt)
        need(not os.path.lexists(out),'output occupied')
        work.rename(out)
        print('Ordinary launch candidate',match['archive'],diff)


if __name__=='__main__':
    run()
