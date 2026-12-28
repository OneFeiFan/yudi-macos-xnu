#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Synthetic newc members and pairing checks. No REC image or private device inputs."""
from pathlib import Path
import runpy
import unittest

ROOT = Path(__file__).resolve().parents[1]
KIT = runpy.run_path(str(ROOT/'tools/boot-menu/wake-joint/kit.py'))
member = KIT['replace_member']
DISPLAY = KIT['DISPLAY']


def record(path, blob):
    name = str(path).encode()+b'\0'
    values = (0, 0o100755, 0, 0, 1, 0, len(blob), 0, 0, 0, 0, len(name), 0)
    raw = bytearray(b'070701'+b''.join(b'%08x' % i for i in values)+name)
    raw += b'\0'*(-len(raw) % 4)
    raw += blob
    return raw+b'\0'*(-len(raw) % 4)


class Wake(unittest.TestCase):
    def test_update_only_named_member(self):
        prefix = record('etc/options', b'unchanged')
        suffix = record('TRAILER!!!', b'')
        for name in (DISPLAY, KIT['LAUNCH']):
            image = prefix+record(name, b'input')+suffix
            member(image, name, b'input', b'combo')
            self.assertEqual(image, prefix+record(name, b'combo')+suffix)

    def test_bad_size_duplicate_path_or_payload(self):
        raw = record(DISPLAY, b'input')
        bad_header = raw.copy()
        bad_header[54:62] = b'00000004'
        for image, new in ((bad_header,b'combo'), (raw,b'longer'), (raw+raw,b'combo'),
                           (record('wrong', b'input'),b'combo'),
                           (raw+record('extra', b'combo'),b'combo')):
            prior = bytes(image)
            with self.assertRaises(ValueError):
                member(image, DISPLAY, b'input', new)
            self.assertEqual(image, prior)

    def test_both_checks_require_matching_input(self):
        def require(condition, reason):
            if not condition:
                raise ValueError(reason)
        # Exercise both insertion sites without importing an assembled release.
        template = """def profiles():
    return base, dict(base, **delta), dict(base, **family), dict(base, **addition), dict(base, **seen), dict(base, **live)
def binding(receipt, hashes, ram):
    lock = select('launcher', ram[LAUNCH])
    return lock['schema'] in ('two-open-menu-v1','two-open-path-v1')
def stage(ram):
    lock = select('launcher', ram[LAUNCH])
    return lock
"""
        env = dict(select=lambda _, schema:dict(schema=schema), LAUNCH='launch', require=require)
        exec(KIT['extend'](template, '0'*64), env)
        for schema, right, wrong in [('two-open-path-v1', KIT['PREV_INPUT'], KIT['NATIVE']),
                                     ('two-open-wake-v1', KIT['NATIVE'], KIT['PREV_INPUT'])]:
            ram = {'launch':schema, str(DISPLAY):right}
            self.assertTrue(env['binding']({}, {}, ram))
            self.assertEqual(schema, env['stage'](ram)['schema'])
            for invalid in ({'launch':schema}, {'launch':schema, str(DISPLAY):wrong}):
                with self.assertRaisesRegex(ValueError, 'input'):
                    env['stage'](invalid)
                with self.assertRaisesRegex(ValueError, 'input'):
                    env['binding']({}, {}, invalid)
        with self.assertRaises(ValueError):
            KIT['extend'](template.split('def stage')[0], '0'*64)


if __name__ == '__main__':
    unittest.main()
