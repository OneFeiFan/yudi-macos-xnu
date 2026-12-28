#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Synthetic Data mount and project entries only. No real df, APFS, or Home."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1]/'tools/boot-menu/storage/guest/guest-space.pl'
TAG = 'yudi-install-bundle-0123abcdef45.5cFa3h2r'
KIT = 'kit-' + 'aa' * 16 + '.sh'


class GuestSpace(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=SCRIPT.parent)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.data = root/'Data'
        self.tmp = self.data/'private/var/tmp'
        self.tmp.mkdir(parents=True)
        self.tmp.chmod(0o1777)
        self.df = root/'df'
        template = SCRIPT.read_text()
        self.script = template.replace("'/System/Volumes/Data'", "'" + str(self.data) + "'")
        self.script = self.script.replace("'/bin/df'", "'" + str(self.df) + "'")
        self.script = self.script.replace('my $owner = 0;', 'my $owner = $<;')
        self.assertNotIn('/System/Volumes/Data', self.script)
        self.assertNotIn('/bin/df', self.script)

    def report(self, free=2222981, mount=None, result=0, unreadable=False):
        # An ordinary account cannot inspect an old root-owned 0700 directory.
        code = self.script
        if unreadable:
            code = code.replace('my @f = lstat $path;', 'my @f; $! = 13;')
        self.df.write_text(f'''#!/bin/sh
[ "$1" = -kP ] && [ "$2" = "{self.data}" ] || exit 8
echo 'Filesystem 1024-blocks Used Available Capacity Mounted on'
echo '/dev/disk3s5 48828124 39990000 {free} 95% {mount or self.data}'
exit {result}
''')
        self.df.chmod(0o700)
        proc = subprocess.run(['perl', '-T', '-'], input=code, text=True, capture_output=True,
                              env={'PATH':'/bin:/usr/bin'}, timeout=4)
        self.assertEqual(proc.stderr, '')
        self.assertNotIn(str(self.data), proc.stdout)
        self.assertNotIn('personal', proc.stdout)
        self.assertNotIn(TAG, proc.stdout)
        self.assertNotIn(KIT, proc.stdout)
        marker, *items = proc.stdout.strip().split()
        self.assertEqual(marker, 'YUDI_GUEST_SPACE1')
        r = dict(item.split('=', 1) for item in items)
        self.assertEqual(r['reclaimable_kib'], 'unknown')
        self.assertEqual(r['host_available_kib'], 'unknown')
        self.assertEqual(proc.returncode, int(r['data'] == 'unknown'))
        return r

    def test_guest_thresholds_only(self):
        for free, level in ((2222981,'above-threshold'), (1048576,'warn'),
                            (262144,'critical'), (0,'critical')):
            r = self.report(free)
            self.assertEqual((r['data'], r['data_available_kib']), (level,str(free)))
            self.assertEqual((r['staging'],r['payload_files'],r['kit_files']), ('measured','0','0'))

    def test_no_substitution_if_not_mounted_or_invalid(self):
        for kw in (dict(mount='/'), dict(free='-5'), dict(free=99999999), dict(result=1)):
            r = self.report(**kw)
            for key in ('data','data_available_kib','staging','kit_files','payload_allocated_kib'):
                self.assertEqual(r[key], 'unknown')

    def test_only_generated_names_and_allocated_blocks(self):
        stage = self.tmp/TAG
        stage.mkdir(mode=0o700)
        payload = stage/'payload.tar.gz'
        with payload.open('xb') as f:
            f.seek(512 * 1024)
            f.write(b'x')
        files = [self.tmp/(KIT + ext) for ext in ('','.gz','.b64')]
        for f in files:
            f.write_bytes(b'kit')
        (self.tmp/'yudi-personal').write_bytes(b'ignore')
        (stage/'personal').write_bytes(b'ignore')
        (self.tmp/(KIT+'.old')).write_bytes(b'ignore')
        (self.tmp/'.yudi-install-backup-bundle').mkdir()
        before = {p:p.stat() for p in (payload,*files)}
        r = self.report()
        self.assertEqual((r['staging'],r['payload_files'],r['kit_files']), ('measured','1','3'))
        self.assertEqual(int(r['payload_allocated_kib']), (payload.stat().st_blocks + 1)//2)
        self.assertEqual(int(r['kit_allocated_kib']), (sum(f.stat().st_blocks for f in files)+1)//2)
        self.assertEqual(before, {p:p.stat() for p in before})
        self.assertEqual(self.report(unreadable=True)['payload_allocated_kib'], 'unknown')

    def test_links_permissions_and_partial_results(self):
        private = self.tmp/'personal'
        private.mkdir(mode=0o700)
        (private/'payload.tar.gz').write_bytes(b'ignore')
        (self.tmp/TAG).symlink_to(private)
        (self.tmp/KIT).symlink_to(private/'payload.tar.gz')
        (self.tmp/(KIT+'.gz')).hardlink_to(private/'payload.tar.gz')
        (self.tmp/(KIT+'.b64')).write_bytes(b'kit')
        r = self.report()
        self.assertEqual((r['staging'],r['payload_files'],r['kit_files']), ('partial','unknown','1'))
        self.tmp.chmod(0o777)
        r = self.report()
        self.assertEqual((r['staging'],r['data']), ('unknown','above-threshold'))


if __name__ == '__main__':
    unittest.main()
