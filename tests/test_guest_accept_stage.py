#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path


class StageTest(unittest.TestCase):
    def test_guarded_job(self):
        mod = runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/guest-tests/accept/stage.py'))
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            for name in mod['PLAYER']:
                p = app/name
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(name.encode())
            setup = mod['setup']
            args = ('ci', '/private/var/tmp/fixtures', tmp)
            with self.assertRaises(ValueError):
                setup(*args)
            original = mod['PLAYER']
            fake = {n:mod['sha256'](n.encode()).hexdigest() for n in original}
            setup.__globals__['PLAYER'] = fake
            job = setup(*args)
            subprocess.run(['sh','-n'],input=job,text=True,check=True)
            self.assertIn("sh ./session.sh prepare",job)
            self.assertIn("codesign --verify --strict --deep",job)
            self.assertIn("open240|open90)",job)
            self.assertIn("CGWindowListCopyWindowInfo",job)
            self.assertLess(len(job),65536)
            for run, assets in [('../bad',args[1]),('xx','/private/var/tmp/trial/../foo')]:
                with self.assertRaises(ValueError):
                    setup(run,assets,tmp)


if __name__ == '__main__':
    unittest.main()
