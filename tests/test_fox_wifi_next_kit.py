#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Audit the local menu-selection package and replay update/rollback on disposable files."""
import argparse
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
NEXT = ROOT/'tools/boot-menu/wifi/queue/next'
BUILD = runpy.run_path(str(NEXT/'kit.py'))
ON, PANEL, KC, pin, digest, swap = (BUILD[k] for k in ('ON','PANEL','KC','pin','digest','swap'))
INSTALLER = '113a5bbaab7249170fee70b695f70d4bf32bca486fdc1138ae1c936640ee2dc3'
RECOVERY = '97753597f0ca1010e805dc1d91f4c1e87b06f5f2ac5c35d517e8528c05dec4f6'
ON_TAR = 'kit-45359a8bc7cd9d8f.tar.gz'


def check(root):
    assert __debug__ and root != ON
    kit = root/'installer'
    pin(kit/'SHA256SUMS', INSTALLER)
    pin(root/'image/recovery.img', RECOVERY)
    pin(ON/'image/recovery.img', BUILD['OLD_IMAGE'])
    pin(ON/'prepared'/ON_TAR, 'c1c6cfa3ac9fecf7f379e99f99f9e67c75d4c7efd713304162ba9f8c49bec681')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](kit)
    prior = runpy.run_path(str(ROOT/'tests/test_fox_wifi_assoc_kit.py'))
    pair = runpy.run_path(str(kit/PANEL/'rec-local.py'))['check_pair']
    switch = runpy.run_path(str(kit/PANEL/BUILD['ROUTE']))
    config = switch['projection'](root/'projection')
    assert config['checks']['KC'] == KC
    before = pair(ON/'image', ON/'prepared')
    after = pair(root/'image', root/'prepared')
    assert before['archive']==ON_TAR and before['desktop']=='desktop-on-v1'
    assert after==dict(before,desktop='desktop-menu-v1',recovery=RECOVERY,archive=after['archive'])
    assert after['approval']=='two-open' and after['wifi']=='route-v2' and after['bundled_wifi_client']
    old = ON/'prepared'/before['archive']
    new = root/'prepared'/after['archive']
    first, old_receipt, old_probe = prior['read'](old)
    last, receipt, probe = prior['read'](new)
    assert first.keys()==last.keys() and last['modules/xnu.ko']==prior['MODULE']
    assert old_receipt['kc_sha256']==BUILD['OLD_KC'] and receipt['kc_sha256']==KC
    assert receipt['desktop']['receipt_sha256']==BUILD['RECEIPT']
    assert probe==swap(old_probe, BUILD['OLD_KC'].encode(), KC.encode())
    assert probe.count(b'rec_wifi_native=1')==1
    # The portable bundle has device-launch at its root, not below rec/tools.
    for name,target in [('boot-menu/rec-memory.py', kit/PANEL/'rec-memory.py'),
                        ('device-launch/fki-budget.sh', kit/'device-launch/fki-budget.sh')]:
        pin(ROOT/'tools'/name, digest(target))
    assert runpy.run_path(str(ROOT/'tools/boot-menu/rec-memory.py'))['boot_profile'](new)[1]==8
    failed={}
    for key, image, runtime in (('old_image_new_package', ON, root), ('new_image_old_package', root, ON)):
        failed[key]=prior['refused'](pair,image/'image',runtime/'prepared','incomplete switch pairing')
    return dict(pair=after, negative=failed, recovery_package=before,
        changed=sorted(k for k in first if first[k]!=last[k]), files=len(last),
        archive_sha256=digest(new), unchanged=sum(first[k]==last[k] for k in last),
        native_flag_count=1, probe_only_kc_changed=True, cores=8, deployed=False)


def replay(root):
    """Reuse the real shell fixture, changing only expected locks and file deltas."""
    path=ROOT/'tests/test_fox_input_pair.py'
    pin(path, '5687d5cc88d7011289e350bb360acb184c3bbd750b2abe5fe9e07027dc96b717')
    code=path.read_text()
    code=swap(code,"before_lock,after_lock=switch['profiles']()[:2]",
              "before_lock,after_lock=switch['profiles']()[-2:]")
    code=swap(code,"desk=runpy.run_path(str(TOOLS/'boot-menu/power-wake/pair.py'))['desktop_lock']",
              "desk=runpy.run_path(str(base/'installer'/PANEL/'power-wake/pair.py'))['desktop_lock']")
    code=swap(code,"self.assertEqual(prev_receipt['desktop'],desk())",
              "self.assertEqual(prev_receipt['desktop'],desk(before_lock['kc']))")
    code=swap(code,"{switch['WPA'],'firmware/kc.bin','REC-INPUT.json','REC-INPUT.sha256','boot-probe.sh'}",
              "{'firmware/kc.bin','REC-INPUT.json','REC-INPUT.sha256','boot-probe.sh'}")
    env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
    env.update(YUDI_REC_CHANGE='rescan', YUDI_REC_COMBINED=str(root), YUDI_REC_PREVIOUS=str(ON/'prepared'),
               YUDI_REC_PREVIOUS_IMAGE=str(ON/'image'))
    output=StringIO()
    with patch.dict(os.environ, env, clear=True), redirect_stdout(output):
        ns=dict(__name__='menu_pair',__file__=str(path),PANEL=PANEL)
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
    args=parser.parse_args()
    root=args.pair.absolute()
    assert root.resolve()==root and ROOT/'out/rec-wifi-next-1228' in root.parents
    tempfile.tempdir=str(root.parent)
    details=check(root)
    details['replay']=replay(root)
    print(json.dumps(details, indent=2, sort_keys=True))
