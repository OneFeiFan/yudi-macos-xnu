# SPDX-License-Identifier: MIT
"""Reproduce the REC lease hook outside a device and outside Git."""
from hashlib import sha256
from pathlib import Path
import runpy
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'tools/boot-menu/wifi/lease'
project = runpy.run_path(str(SRC/'portable.py'))['project']
fixture = runpy.run_path(str(ROOT/'tests/test_fox_wifi_lease.py'))


class RecoveryLease(unittest.TestCase):
    def setUp(self):
        ctx = tempfile.TemporaryDirectory()
        self.addCleanup(ctx.cleanup)
        self.src = Path(ctx.name)
        self.hook = project((SRC/'hook.sh').read_bytes())
        (self.src/'hook.sh').write_bytes(self.hook)
        self.client = fixture['Lease']()
        self.addCleanup(self.client.doCleanups)
        scope = self.client.setUp.__globals__
        scope['SRC'] = self.src
        # One escaped newline between the address label and valid_lft.
        scope['BB'] = scope['BB'].replace('global $7"', r'global $7\\       valid_lft forever preferred_lft forever"')
        self.client.setUp()

    def test_arm_shell_expiry_and_renewal(self):
        self.assertEqual(sha256(self.hook).hexdigest(),
                         'd85da204da7d8acb6be6791c1887cd08a16ec6760e7be01700aaea934225ee8e')
        lease = self.client
        lease.reserve()
        for invalid in ('1', '01', '4294967296', '-1', '1e2'):
            lease.event('bound', lease=invalid, ok=False)
        lease.event('bound', lease='3599')
        self.assertIn('\\       valid_lft', (lease.base/'run/address').read_text())
        for seconds in (3599, 2147483648, 4294967295):
            lease.event('renew', lease=str(seconds))
            deadline = (lease.base/'lease.ready').read_text().split()[1]
            self.assertEqual(int(deadline), 10+seconds)
            lease.event('recover')
        lease.event('release', fixture['KEY'])
        lease.cleared()

    def test_never_release_foreign_address(self):
        lease = self.client
        lease.acquire()
        address = lease.base/'run/address'
        original = address.read_text()
        for replacement in ('x\\ ', '\\\\ ', '\\ invalid '):
            address.write_text(original.replace('\\ ', replacement))
            before = lease.snapshot()
            lease.event('release', fixture['KEY'], ok=False)
            self.assertEqual(before, lease.snapshot())
        address.write_text(original)
        lease.event('release', fixture['KEY'])
        lease.cleared()

    def test_unknown_hook_rejected(self):
        with self.assertRaises(ValueError):
            project(self.hook)


if __name__ == '__main__':
    unittest.main()
