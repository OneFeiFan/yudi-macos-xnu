#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check private wake images and reject cross-pairs using the real offline selector."""
import argparse
import json
from pathlib import Path
import runpy
import tempfile

ROOT = Path(__file__).resolve().parents[1]
KIT = runpy.run_path(str(ROOT/'tools/boot-menu/wake-joint/kit.py'))
BASE, PANEL, DISPLAY, LAUNCH = (KIT[k] for k in ('BASE', 'PANEL', 'DISPLAY', 'LAUNCH'))
TEST = runpy.run_path(str(ROOT/'tests/test_fox_wifi_return_path_kit.py'))
RECOVERY = '5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901'
INSTALLER = 'e99f544cc7cca21f508ab3e06d1f2dad16bb9930ae7966daf61feff9aad84fe0'


def check(root):
    data = TEST['audit'](root, build=KIT, installer=INSTALLER, recovery=RECOVERY,
                         previous='kit-5d068dac8b58e30f.tar.gz',
                         previous_hash='dcdcb24392adb6eb843bacfefcc258a4d928c336db2cd973609aba2814cdcf5f')
    receipt = json.loads((root/'build.json').read_bytes())
    assert receipt['archive_sha256'] == data['archive_sha256'] and receipt['deployed'] is False
    assert receipt['installer'] == INSTALLER and receipt['recovery'] == RECOVERY
    assert receipt['changes'] == {str(LAUNCH):KIT['digest'](root/'projection'/LAUNCH),
                                  str(DISPLAY):KIT['NATIVE']}
    assert receipt['keyboard_receipt'] == KIT['CHORD'] and receipt['station_receipt'] == KIT['RECEIPT']
    route = runpy.run_path(str(root/'installer'/PANEL/KIT['NEXT']['ROUTE']))
    before, after = route['profiles']()[-2:]
    assert before['schema'] == 'two-open-path-v1' and after['schema'] == 'two-open-wake-v1'
    for title, profile, wrong_input in [('new_radio_old_input', after, KIT['PREV_INPUT']),
                                        ('old_radio_new_input', before, KIT['NATIVE'])]:
        data['negative'][title] = TEST['reject'](route['check_wake_input'], 'input', profile,
                                                 {str(DISPLAY):wrong_input})
    data['ramdisk'] = receipt['changes']
    data['replay'] = TEST['replay'](root, previous=BASE, with_input=True)
    return data


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pair', type=Path)
    target = parser.parse_args().pair.absolute()
    assert target == target.resolve() and target.parent == KIT['OUT']
    tempfile.tempdir = str(target.parent)
    print(json.dumps(check(target), sort_keys=True, indent=2))
