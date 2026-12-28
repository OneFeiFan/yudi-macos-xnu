#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Audit the private WPA-only increment and replay a two-ramdisk recovery switch."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import shutil
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
BUILD=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/return-path/kit.py'))
BASE,PANEL,KC,WPA,ELF,pin,digest,swap=(
    BUILD[k] for k in ('BASE','PANEL','KC','WPA','ELF','pin','digest','swap'))
INSTALLER='ad6af06700c60a70d87f5b7ab0bfcdc496371f65451e98765a99cc0cab11e9a6'
RECOVERY='775702c1a6fe515b9218c1412547070eae644f3fcae216edc8156ca8bf09a221'
PREV_TAR='kit-d4e051bead037cba.tar.gz'


def reject(fn, why, *args):
    try:
        fn(*args)
    except ValueError as err:
        assert why in str(err), err
        return str(err)
    raise AssertionError('accepted a mixed selection')


def audit(root, *, build=BUILD, installer=INSTALLER, recovery=RECOVERY, previous=PREV_TAR,
          previous_hash='e64347f297b5ca49390a4a1ddf35971683d4773a0c8482b8587e69540d8bffd3'):
    BUILD, INSTALLER, RECOVERY, PREV_TAR = build, installer, recovery, previous
    BASE, ELF = build['BASE'], build['ELF']
    assert build['KC']==KC and build['WPA']==WPA and build['PANEL']==PANEL
    kit=root/'installer'
    pin(kit/'SHA256SUMS', INSTALLER)
    pin(root/'image/recovery.img', RECOVERY)
    pin(BASE/'image/recovery.img', BUILD['PREV_IMAGE'])
    pin(BASE/'prepared'/PREV_TAR,previous_hash)
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](kit)
    prior=runpy.run_path(str(ROOT/'tests/test_fox_wifi_assoc_kit.py'))
    pair=runpy.run_path(str(kit/PANEL/'rec-local.py'))['check_pair']
    route=runpy.run_path(str(kit/PANEL/BUILD['NEXT']['ROUTE']))
    cfg=route['projection'](root/'projection')
    prev=route['projection'](BASE/'projection')
    assert cfg['checks']['KC']==prev['checks']['KC']==KC
    assert cfg['checks']['WPA']==ELF and prev['checks']['WPA']==BUILD['OLD']
    script=BUILD['LAUNCH']
    assert (root/'projection'/script).read_text()==swap(
        (BASE/'projection'/script).read_text(),BUILD['OLD'],ELF)
    old=pair(BASE/'image',BASE/'prepared')
    new=pair(root/'image',root/'prepared')
    assert old['archive']==PREV_TAR and old['desktop']=='desktop-menu-v1'
    assert new==dict(old,recovery=RECOVERY,archive=new['archive'])
    assert new['approval']=='two-open' and new['wifi']=='route-v2' and new['bundled_wifi_client']
    archive=root/'prepared'/new['archive']
    before,first,previous=prior['read'](BASE/'prepared'/old['archive'])
    after,current,probe=prior['read'](archive)
    assert before.keys()==after.keys() and after['modules/xnu.ko']==prior['MODULE']
    assert first['kc_sha256']==current['kc_sha256']==KC and current['desktop']==first['desktop']
    assert current['desktop']['receipt_sha256']==BUILD['NEXT']['RECEIPT']
    assert after[str(WPA)]==ELF and before[str(WPA)]==BUILD['OLD']
    changed=sorted(n for n in after if before[n]!=after[n])
    assert changed==sorted(['REC-INPUT.json','REC-INPUT.sha256',str(WPA)])
    assert previous==probe and probe.count(b'rec_wifi_native=1')==1
    for key,target in [('boot-menu/rec-memory.py',kit/PANEL/'rec-memory.py'),
                       ('device-launch/fki-budget.sh',kit/'device-launch/fki-budget.sh')]:
        pin(ROOT/'tools'/key,digest(target))
    assert runpy.run_path(str(ROOT/'tools/boot-menu/rec-memory.py'))['boot_profile'](archive)[1]==8
    bad={'ambiguous_kc':reject(route['select'],'ambiguous kc','kc',KC)}
    for label,image,runtime in [('new_image_old_package',root,BASE),('old_image_new_package',BASE,root)]:
        bad[label]=reject(pair,'incomplete switch pairing',image/'image',runtime/'prepared')
        with tempfile.TemporaryDirectory(dir=root.parent) as td:
            run=Path(td)
            table=(image/'image/ramdisk.sha256').read_text().replace('  ','  /')
            (run/'REC-INPUT.sha256').write_text(table)
            bad[label+'_stage']=reject(route['stage'],'wrong projection for recovery',run,runtime/'projection')
    with tempfile.TemporaryDirectory(dir=root.parent) as td:
        proj=Path(td)/'mixed'
        shutil.copytree(root/'projection',proj)
        shutil.copyfile(BASE/'projection'/WPA,proj/WPA)
        bad['old_wpa']=reject(route['projection'],'changed '+str(WPA),proj)
    return dict(pair=new,recovery_package=old,changed=changed,unchanged=len(after)-len(changed),
                negative=bad,archive_sha256=digest(archive),probe_unchanged=True,
                native_flag_count=1,cores=8,kc=KC,station=ELF,deployed=False)


def replay(root, *, previous=BASE, with_input=False):
    BASE = previous
    # Exact same checked-in shell fixture. Use the final two station locks,
    # same guest KC and the exact three-file delta expected with this renewal.
    path=ROOT/'tests/test_fox_input_pair.py'
    pin(path,'5687d5cc88d7011289e350bb360acb184c3bbd750b2abe5fe9e07027dc96b717')
    code=swap(path.read_text(),"before_lock,after_lock=switch['profiles']()[:2]",
              "before_lock,after_lock=switch['profiles']()[-2:]")
    code=swap(code,"desk=runpy.run_path(str(TOOLS/'boot-menu/power-wake/pair.py'))['desktop_lock']",
              "desk=runpy.run_path(str(base/'installer'/PANEL/'power-wake/pair.py'))['desktop_lock']")
    code=swap(code,"self.assertEqual(prev_receipt['desktop'],desk())",
              "self.assertEqual(prev_receipt['desktop'],desk(before_lock['kc']))")
    code=swap(code,"{switch['WPA'],'firmware/kc.bin','REC-INPUT.json','REC-INPUT.sha256','boot-probe.sh'}",
              "{switch['WPA'],'REC-INPUT.json','REC-INPUT.sha256'}")
    if with_input:
        code=swap(code,"'rescan':{'system/bin/yudi-recovery.sh'},",
                  "'rescan':panel | {'system/bin/yudi-recovery.sh'},")
        code=swap(code,"'rescan':('system/bin/yudi-recovery.sh',),",
                  "'rescan':('system/bin/yudi-recovery.sh','system/bin/yudi-native-display'),")
    env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
    env.update(YUDI_REC_CHANGE='rescan',YUDI_REC_COMBINED=str(root),YUDI_REC_PREVIOUS=str(BASE/'prepared'),
               YUDI_REC_PREVIOUS_IMAGE=str(BASE/'image'))
    output=StringIO()
    with patch.dict(os.environ,env,clear=True),redirect_stdout(output):
        ns=dict(__name__='return_pair',__file__=str(path),PANEL=PANEL)
        exec(compile(code,str(path),'exec'),ns)
        ns['PAIR']=runpy.run_path(str(root/'installer'/PANEL/'input-pair.py'))
        ns['Pair']('test_local_update').debug()
    assert 'Both cross-pair selections refused' in output.getvalue()
    return output.getvalue().splitlines()


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pair',type=Path)
    root=parser.parse_args().pair.absolute()
    assert root.resolve()==root and BUILD['OUT'] in root.parents
    tempfile.tempdir=str(root.parent)
    details=audit(root)
    details['replay']=replay(root)
    print(json.dumps(details,indent=2,sort_keys=True))
