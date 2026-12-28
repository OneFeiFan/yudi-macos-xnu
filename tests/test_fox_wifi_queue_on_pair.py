#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the actual final binding functions with a disposable receipt."""
from copy import deepcopy
from pathlib import Path
import json
import runpy
import shutil
import sys
import tarfile
import tempfile


def receipt(archive):
    with tarfile.open(archive, 'r|gz') as tar:
        for entry in tar:
            if entry.name in ('./REC-INPUT.json', 'REC-INPUT.json'):
                if not entry.isfile() or not 0 < entry.size < 1024 * 1024:
                    raise ValueError('unexpected receipt')
                return json.load(tar.extractfile(entry))
    raise ValueError('missing receipt')


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError('mismatched input accepted')


def check(installer, archive, guest, app, overlay):
    kit = Path('rec/tools/boot-menu')
    src = installer / kit
    previous = runpy.run_path(str(src / 'power-wake/pair.py'))
    old = receipt(archive)
    with tempfile.TemporaryDirectory(dir=overlay.parent) as td:
        root = Path(td) / kit
        shutil.copytree(src, root)
        shutil.copytree(overlay / 'updates' / kit, root, dirs_exist_ok=True)
        power = runpy.run_path(str(root / 'power-wake/pair.py'))
        menu = runpy.run_path(str(root / 'wifi/switch/menu/release.py'))
        new = deepcopy(old)
        new['desktop'] = power['desktop_pair'](guest, app)
        new['kc_sha256'] = new['desktop']['kc_sha256']
        new['switch'] = menu['select']('kc', new['kc_sha256'])
        assert {k for k in new if new[k] != old[k]} == {'desktop', 'kc_sha256', 'switch'}

        def hashes(r):
            return {power['KC']: r['kc_sha256'], power['BRIDGE']: r['bridge_sha256'],
                    menu['WPA']: r['wifi']['files']['wpa_supplicant']}

        def ram(r):
            s = r['switch']
            return {menu['LAUNCH']: s['launcher'], menu['ARCHIVE']: s['archive'],
                    menu['THEME']: s['theme'], 'system/bin/recovery': s['recovery']}

        route = previous['binding'](old, hashes(old))
        for r, other in ((old, new), (new, old)):
            assert power['binding'](r, hashes(r)) == route
            assert menu['binding'](r, hashes(r), ram(r))
            rejected(menu['binding'], r, hashes(r), ram(other))
            rejected(power['binding'], r, hashes(other))
            rejected(menu['binding'], r, hashes(other), ram(r))
            for key in ('desktop', 'power'):
                rejected(power['binding'], {k: v for k, v in r.items() if k != key}, hashes(r))
        rejected(previous['binding'], new, hashes(new))
        print('PASS two bound receipts, 11 mixed or missing inputs rejected, parent route unchanged')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    check(*(Path(x).resolve() for x in sys.argv[1:]))
