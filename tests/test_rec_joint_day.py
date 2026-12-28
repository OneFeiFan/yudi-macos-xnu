#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the complete new pair and recovery using real private components, never ADB."""
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'tools/boot-menu/joint-day'
PKG = runpy.run_path(str(HERE/'build.py'))
SESSION = runpy.run_path(str(ROOT/'tests/test_rec_session_kit.py'))
ORIGINAL = SESSION['TARGET']
digest = PKG['sha']


def archive(root):
    path, = (root/'prepared').glob('kit-*.tar.gz')
    return runpy.run_path(str(HERE.parent/'memory/fit/pair.py'))['files'](path)


def check(candidate):
    record = json.loads((candidate/'build.json').read_text())
    assert record['schema'] == 'joint-day-v1' and record['paired'] and not record['deployed']
    assert record['proof']['entries'] == 4422 and record['boot'] == PKG['BOOT']
    assert record['kc'] == PKG['CACHE']['KC'] and record['previous'] == PKG['CACHE']['REC']
    kit = candidate/'installer'
    expected = {PKG['PANEL']: PKG['PEN'], PKG['BUNDLE']: PKG['ZIP'],
                PKG['FIRST']: runpy.run_path(str(HERE/'files.py'))['CONTROLLER'],
                PKG['LAUNCH']: record['ramdisk'][PKG['LAUNCH']]}
    assert record['changes'] == expected and record['selector'] == PKG['SELECT']
    assert digest(kit/'rec-onboard/yudi-file-first') == expected[PKG['FIRST']]
    assert digest(kit/'SHA256SUMS') == record['installer']
    before = PKG['inventory'](ORIGINAL/'installer')
    after = PKG['inventory'](kit)
    assert before.keys() == after.keys()
    assert {k: v for k, v in after.items() if before[k] != v} == record['installer_delta']
    assert digest(ORIGINAL/'prepared/kit-b87b688de2e2685d.tar.gz') == (
        '22b5416584fc15718bfb3ba275989be04e182956bbb3b46821ef63902f609dc5')
    old, first = archive(ORIGINAL)
    new, second = archive(candidate)
    changed = {k for k in old if old[k] != new.get(k)}
    print('runtime changes', sorted(changed))
    assert old.keys() == new.keys() and all(old[k][0] == new[k][0] for k in old)
    assert changed == {'start.sh', 'sha256.installed', 'REC-INPUT.json', 'REC-INPUT.sha256'}
    assert new['firmware/kc.bin'][1] == record['kc'] and new['start.sh'][1] == record['launcher']
    left, right = [json.loads(t['REC-INPUT.json']) for t in (first, second)]
    changes = {k for k in left if left[k] != right.get(k)}
    print('receipt changes', sorted(changes))
    assert left.keys() == right.keys() and changes == {'exchange', 'switch', 'recovery_sha256'}
    assert right['switch']['archive'] == right['exchange']['finder'] == PKG['ZIP']
    assert right['switch']['launcher'] == expected[PKG['LAUNCH']]
    assert right['recovery_sha256'] == record['recovery']
    assert right['switch']['selector'] == record['selector']
    print('unchanged host, KC, GPU, radio, memory, CPU, probe and file modes')
    with TemporaryDirectory(dir=candidate.parent) as temp:
        SESSION['simulate'](Path(temp), candidate)


if __name__ == '__main__':
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit('use python3 -IB tests/test_rec_joint_day.py out/.../candidate')
    root = Path(sys.argv[1]).resolve(strict=True)
    assert ROOT/'out' in root.parents
    check(root)
