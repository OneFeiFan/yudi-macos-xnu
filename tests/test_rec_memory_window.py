# SPDX-License-Identifier: MIT
"""Offline recovery boot capture tests. No live device or private logs required."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

MODULE = Path(__file__).resolve().parents[1]/'tools/boot-menu/memory/window'
API = runpy.run_path(str(MODULE/'read.py'))
P = API['PROJ']
BOOT = '01234567-89ab-cdef-0123-456789abcdef'
MEM = (15881200, 4200000, 4000, 50, 40000, 20000, 100000, 1122304, 180000)
ZONE = 'Node 0, zone   Normal    31  6  3047  3762  4056  4886  2162  696  173  80  28  \n'


class Window(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        for i, stage in enumerate(('init', 'services', 'decrypted'), 1):
            for k, v in {'boot': BOOT+'\n', 'mem': self.memory(i), 'buddy': ZONE,
                         'begin': f'{i}.00 0.20\n', 'end': f'{i}.01 0.22\n'}.items():
                (self.d/(stage+'.'+k)).write_text(v)

    def memory(self, i):
        return ''.join(f'{k}:  {v+i*(k == "KReclaimable")} kB\n'
                       for k, v in zip(API['FIELDS'], MEM))

    def test_capture(self):
        r = API['read'](self.d)
        self.assertFalse(r['loader_observed'])
        self.assertTrue(r['early_observed'])
        self.assertNotIn(BOOT, json.dumps(r))
        self.assertIsNone(r['contiguous_capacity_mib'])
        self.assertEqual([s['boot_ms'] for s in r['stages']], [1000, 2000, 3000])
        last = r['stages'][-1]
        self.assertEqual(last['normal_ge2m_mib'], 272)
        self.assertEqual(last['misc_reclaimable_kib'], 80003)
        self.assertEqual(last['change_misc_reclaimable_kib'], 1)
        self.assertEqual(last['change_CmaFree'], 0)

    def test_inconsistent_or_incomplete(self):
        for name, value in [('services.boot', 'f'+BOOT[1:]), ('services.end', '3.01 0.21'),
                            ('services.begin', '1.00 0.21'), ('init.end', '0.99 0.20'),
                            ('decrypted.buddy', ZONE+ZONE), ('services.buddy', ZONE+'junk'),
                            ('init.mem', self.memory(1)+'CmaFree:  32 kB\n'),
                            ('services.mem', self.memory(2).replace('15881200', '15881201')),
                            ('decrypted.mem', self.memory(3).replace('180000', '2000000')),
                            ('decrypted.mem', ''), ('init.buddy', ZONE.replace('  28', ''))]:
            with self.subTest(name=name, value=value[:32]):
                path = self.d/name
                saved = path.read_bytes()
                path.write_text(value)
                try:
                    with self.assertRaises(ValueError):
                        API['read'](self.d)
                finally:
                    path.write_bytes(saved)
        (self.d/'decrypted.mem').unlink()
        (self.d/'decrypted.mem').symlink_to(self.d/'services.mem')
        with self.assertRaises(ValueError):
            API['read'](self.d)

    def test_reject_mixed_launch(self):
        f = self.d/('zero-diag-recovery-'+BOOT+'-1.boot.log')
        for ids in (['f'+BOOT[1:]], [BOOT, BOOT], []):
            f.write_text(''.join('BOOT_START mode=desktop boot_id='+x+'\n' for x in ids))
            with self.assertRaisesRegex(ValueError, 'launch identity'):
                API['read'](self.d, self.d/'missing', f)
        with self.assertRaises(ValueError):
            API['read'](self.d, None, f)

    def test_injection(self):
        a = b'    mount tmpfs tmpfs /tmp\n'
        b = b'    class_start default\n'
        updated = P['inject'](a+b)
        text = updated.decode()
        self.assertEqual(text.count('    copy '), 15)
        marks = [a.decode(), 'mkdir /tmp/yudi-memory 0700 root root', 'init.begin',
                 'init.end', 'services.begin', 'services.end', b.decode(),
                 'on property:twrp.user.0.decrypt=1', 'decrypted.begin', 'decrypted.end']
        indexes = [text.index(x) for x in marks]
        self.assertEqual(sorted(indexes), indexes)
        self.assertNotIn('/data', text)
        for bad in (a, b, b+a, a+a+b, a+b+b, updated):
            with self.assertRaises(ValueError):
                P['inject'](bad)


if __name__ == '__main__':
    unittest.main()
