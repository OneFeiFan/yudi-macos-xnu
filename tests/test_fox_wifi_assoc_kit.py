#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline comparison with the two pinned, same-device 26B123 runtime packages."""
import argparse
import json
from pathlib import Path
import runpy
import tarfile

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT/'tools/boot-menu'
SRC = runpy.run_path(str(MENU/'wifi/queue/assoc/kit.py'))
BASE = SRC['BASE']
OLD_IMAGE = SRC['ORIG']
KC = SRC['NEW_KC']
PANEL = SRC['PANEL']
OLD_KC = '65cd6ba2429d4c73fc7c0a6246996bf7c190d490e63325ad27c790745e3a4097'
OLD_TAR = 'kit-fd25f84d143927dd.tar.gz'
MODULE = 'c03b3c03e4c51d53fa5fa7acb0838d22390a95102d486c3ae6e1094a9fbcfe5e'
PIN = SRC['pin']


def read(archive):
    # check_pair has already streamed checksums of every file.
    names = {'REC-INPUT.json','boot-probe.sh','sha256.installed'}
    fields = {}
    with tarfile.open(archive,'r|gz') as tar:
        for member in tar:
            name = member.name.removeprefix('./')
            if name in names:
                assert name not in fields and member.isfile() and member.size <= (1 << 20)
                fields[name] = tar.extractfile(member).read()
                if fields.keys() == names:
                    break
    table = {n:h for h,n in (line.split('  ',1) for line in
                              fields['sha256.installed'].decode().splitlines())}
    return table, json.loads(fields['REC-INPUT.json']), fields['boot-probe.sh']


def refused(check, image, prepared, reason):
    try:
        check(image,prepared)
    except ValueError as error:
        assert reason in str(error), error
        return str(error)
    raise AssertionError('accepted a wrong pair')


def compare(root, missing):
    kit = root/'installer'
    PIN(kit/'SHA256SUMS','c6ffeb47abc18b8336612612d35b85b6922d37b1a64d909adbb0f7afa81eb802')
    PIN(root/'image/recovery.img','f9120ebd69c263bb6a7513c31e48bf0b78dc6868477bab2d3b60a08cd6db2473')
    PIN(BASE/'prepared'/OLD_TAR,'1fb97fb7e65fdb8a85047ff75c0acc756eebea02b238895bc8166a330d944127')
    runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['verify'](kit)
    check = runpy.run_path(str(kit/PANEL/'rec-local.py'))['check_pair']
    current = check(root/'image',root/'prepared')
    previous = check(OLD_IMAGE,BASE/'prepared')
    assert previous['archive'] == OLD_TAR
    assert current['desktop']=='desktop-on-v1' and previous['desktop']=='desktop-family-v1'
    assert current['approval']=='two-open' and current['wifi']=='route-v2'
    assert current['bundled_wifi_client'] and current['onboard']=='finder-once-v1'
    old = BASE/'prepared'/previous['archive']
    new = root/'prepared'/current['archive']
    before, first, original = read(old)
    after, next_receipt, updated = read(new)
    assert before.keys()==after.keys() and after['modules/xnu.ko']==MODULE
    changed = sorted(k for k in before if before[k]!=after[k])
    assert changed==sorted(['REC-INPUT.json','REC-INPUT.sha256','boot-probe.sh','firmware/kc.bin'])
    assert before['firmware/kc.bin']==OLD_KC and after['firmware/kc.bin']==KC
    assert first.keys()==next_receipt.keys() and {k for k in first if first[k]!=next_receipt[k]}=={
        'desktop','kc_sha256','recovery_sha256','switch'}
    assert updated==SRC['single'](original,OLD_KC.encode(),KC.encode())
    assert updated.count(b'rec_wifi_native=1')==1
    assert runpy.run_path(str(MENU/'rec-memory.py'))['boot_profile'](new)[1]==8
    denied = {}
    for label, image, prepared in (
            ('old_image_new_package',OLD_IMAGE,root/'prepared'),
            ('new_image_old_package',root/'image',BASE/'prepared')):
        denied[label]=refused(check,image,prepared,'incomplete switch pairing')
    if missing:
        denied['missing_native']=refused(check,root/'image',missing,'missing native station mode')
    return dict(pair=current, negative=denied, changed=changed, files=len(after),
                archive_sha256=SRC['digest'](new), unchanged=len(after)-len(changed),
                native_flag_count=1, probe_only_kc_changed=True, cores=8, deployed=False)


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pair',type=Path)
    parser.add_argument('--missing-native',type=Path)
    args=parser.parse_args()
    print(json.dumps(compare(args.pair.resolve(),args.missing_native.resolve() if args.missing_native else None),
                     indent=2,sort_keys=True))
