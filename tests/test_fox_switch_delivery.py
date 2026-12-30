#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Public negative tests and opt-in replay from a private OrangeFox pair."""
import json
import os
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT/'tools/boot-menu'
SW = runpy.run_path(str(MENU/'input-pair.py'))['switch_api']()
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
        # Verify the archive and image with the current read-only pair checker.
        result = runpy.run_path(str(MENU/'rec-local.py'))['check_pair'](root/'image', root/'prepared')
        self.assertEqual(result['approval'], 'two-open')
        names = {p: h for h, p in (s.split('  ', 1) for s in
                                  (root/'image/ramdisk.sha256').read_text().splitlines())}
        lock = SW['select']('launcher', names[SW['LAUNCH']])
        self.assertEqual(names[SW['THEME']], lock['theme'])
        self.assertEqual(names[SW['ARCHIVE']], lock['archive'])
        self.assertEqual(result['desktop'], runpy.run_path(
            str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])['schema'])


if __name__ == '__main__':
    unittest.main()
