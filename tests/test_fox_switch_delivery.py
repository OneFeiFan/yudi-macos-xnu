#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Public negative tests and opt-in replay from a private OrangeFox pair."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT/'tools/boot-menu'
SW = runpy.run_path(str(MENU/'wifi/switch/menu/release.py'))
LOCK = SW['locked']()
KC = 'firmware/kc.bin'
WPA = SW['WPA']


class SwitchDelivery(unittest.TestCase):
    def setUp(self):
        self.ram = {SW['LAUNCH']: LOCK['launcher'], SW['THEME']: LOCK['theme'],
                    'system/bin/recovery': LOCK['recovery'], SW['ARCHIVE']: LOCK['archive']}
        self.files = {KC: LOCK['kc'], WPA: LOCK['station']}
        self.receipt = dict(desktop=json.loads((MENU/'wifi/desktop/paired.lock.json').read_text()),
                            switch=LOCK, kc_sha256=LOCK['kc'], exchange=dict(finder=LOCK['archive']),
                            wifi=dict(files=dict(wpa_supplicant=LOCK['station'])))

    def test_reject_partial_recovery_or_station(self):
        check = SW['binding']
        self.assertTrue(check(self.receipt, self.files, self.ram))
        for table in (self.ram, self.files, self.receipt):
            for key in tuple(table):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    changed = dict(table, **{key: {} if isinstance(table[key], dict) else '0'*64})
                    check(*(changed if t is table else t for t in (self.receipt, self.files, self.ram)))

    def test_old_scan_profile_is_not_interchangeable(self):
        power = runpy.run_path(str(MENU/'power-wake/pair.py'))
        old, new = SW['profiles']()[:2]
        self.assertEqual({k for k in old if old[k] != new[k]}, {'kc', 'launcher', 'projection', 'schema', 'station'})
        new_desk = power['desktop_lock'](new['kc'])
        receipt = dict(self.receipt, desktop=new_desk, kc_sha256=new['kc'], switch=new,
                       wifi=dict(files=dict(wpa_supplicant=new['station'])))
        ram = dict(self.ram, **{SW['LAUNCH']: new['launcher']})
        files = {KC: new['kc'], WPA: new['station']}
        self.assertTrue(SW['binding'](receipt, files, ram))
        for key in ('desktop', 'kc_sha256', 'switch', 'wifi'):
            with self.subTest(key=key), self.assertRaises(ValueError):
                SW['binding'](dict(receipt, **{key: self.receipt[key]}), files, ram)
        with self.assertRaises(ValueError):
            power['binding']({'kc_sha256': new['kc']}, files)
        with self.assertRaises(ValueError):
            SW['binding']({}, {WPA: new['station']}, {})
        with self.assertRaises(ValueError):
            SW['binding'](receipt, {KC: new['kc'], WPA: old['station']}, ram)
        with self.assertRaises(ValueError):
            power['desktop_lock']('0'*64)
        with self.assertRaises(ValueError):
            SW['binding'](receipt, files, self.ram)
        with self.assertRaises(ValueError):
            SW['binding'](self.receipt, self.files, ram)

    def test_family_needs_exact_launcher_even_with_same_station(self):
        power = runpy.run_path(str(MENU/'power-wake/pair.py'))
        _, scan, family = SW['profiles']()
        self.assertEqual({k for k in family if scan[k]!=family[k]},
                         {'schema', 'kc', 'projection', 'launcher'})
        receipt = dict(self.receipt, desktop=power['desktop_lock'](family['kc']),
                       kc_sha256=family['kc'], switch=family,
                       wifi=dict(files=dict(wpa_supplicant=family['station'])))
        ram = dict(self.ram, **{SW['LAUNCH']: family['launcher']})
        files = {KC:family['kc'], WPA:family['station']}
        self.assertTrue(SW['binding'](receipt, files, ram))
        with self.assertRaises(ValueError):
            SW['binding'](receipt,files,dict(ram,**{SW['LAUNCH']:scan['launcher']}))
        with self.assertRaises(ValueError):
            SW['binding'](receipt,dict(files,**{KC:scan['kc']}),ram)
        with self.assertRaises(ValueError):
            power['binding']({'kc_sha256':family['kc']}, files)

    def test_reject_silent_downgrade(self):
        check = SW['binding']
        ordinary = {WPA: LOCK['original_station']}
        self.assertFalse(check({}, ordinary, {}))
        for name in (SW['LAUNCH'], SW['THEME'], 'system/bin/recovery'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check({}, ordinary, {name: self.ram[name]})
        with self.assertRaises(ValueError):
            check({}, self.files, {})
        with self.assertRaises(ValueError):
            check(self.receipt, ordinary, {})

    @unittest.skipUnless(os.environ.get('YUDI_SWITCH_PACKAGE'), 'requires local prepared image pair')
    def test_delivery(self):
        self.assertTrue(__debug__, 'assertions required for switch replay')
        root = Path(os.environ['YUDI_SWITCH_PACKAGE']).resolve()
        source = Path(os.environ['YUDI_SWITCH_SOURCE']).resolve()
        image, prepared = root/'image', root/'prepared'
        linked = Path(os.environ.get('YUDI_SWITCH_LINK', root/'link')).resolve()
        installer = Path(os.environ.get('YUDI_SWITCH_INSTALLER', root/'installer')).resolve()
        # Verify the actual payload with the current public verifier. Do not execute
        # code from an archive or flash anything. Compare the bundled verifier too.
        for name in ('rec-local.py', 'input-pair.py', 'wifi/switch/menu/release.py',
                     'wifi/switch/menu/release.lock.json', 'wifi/switch/menu/rescan.lock.json',
                     'wifi/switch/menu/family.lock.json', 'wifi/desktop/family.lock.json',
                     'power-wake/pair.py', 'wifi/desktop/rescan.lock.json', 'rec-files.py'):
            self.assertEqual((MENU/name).read_bytes(), (installer/'rec/tools/boot-menu'/name).read_bytes())
        result = runpy.run_path(str(MENU/'rec-local.py'))['check_pair'](image, prepared)
        self.assertEqual(result['approval'], 'two-open')
        spec = SW['projection'](source)
        lock = SW['select']('kc', spec['checks']['KC'])
        self.files.update({KC: lock['kc'], WPA: lock['station']})
        self.assertEqual(result['desktop'], runpy.run_path(
            str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])['schema'])
        names = {v: k for k, v in (s.split('  ', 1) for s in (image/'ramdisk.sha256').read_text().splitlines())}
        pair = runpy.run_path(str(MENU/'input-pair.py'))
        with (image/'recovery.img').open('rb') as f, tempfile.TemporaryFile() as data:
            length = struct.unpack_from('<I', f.read(4096), 12)[0]
            subprocess.run(['lz4', '-dc'], input=f.read(length), stdout=data, check=True, timeout=30)
            data.seek(0)
            ram = pair['cpio_files'](data, names)
        self.assertEqual(names, {k: hashlib.sha256(v).hexdigest() for k, v in ram.items()})
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            candidate = Path(d)
            (candidate/'switch.json').write_bytes((source/'switch.json').read_bytes())
            with tarfile.open(prepared/result['archive'], 'r|gz') as archive:
                for item in archive:
                    name = item.name.removeprefix('./')
                    if name not in (WPA, KC):
                        continue
                    self.assertTrue(item.isfile())
                    if name == WPA:
                        self.assertEqual(item.mode & 0o777, 0o700)
                    path = candidate/name
                    path.parent.mkdir(exist_ok=True)
                    path.write_bytes(archive.extractfile(item).read())
                    self.assertEqual(SW['digest'](path), self.files[name])
            for name, expected in spec['files'].items():
                path = candidate/name
                path.parent.mkdir(parents=True, exist_ok=True)
                if name == SW['XML']:
                    path.write_bytes(ram[SW['THEME']])
                elif name in (SW['ARCHIVE'], SW['LAUNCH']):
                    path.write_bytes(ram[name])
                elif name == 'menu.patch':
                    path.write_bytes((linked/'menu/switch-menu.patch').read_bytes())
                elif name != WPA:
                    path.write_bytes((linked/'history/patched'/name).read_bytes())
                self.assertEqual(SW['digest'](path), expected, name)
            replay = runpy.run_path(str(ROOT/'tests/test_fox_wifi_switch_menu.py'))
            replay['main'](candidate, candidate/'firmware')


if __name__ == '__main__':
    unittest.main()
