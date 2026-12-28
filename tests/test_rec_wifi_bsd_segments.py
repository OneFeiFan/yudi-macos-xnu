# SPDX-License-Identifier: MIT
"""Use the same two WCL requests against the previous and revised selection code."""
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'tools/boot-menu/wifi/queue/segments'


class SplitScan(unittest.TestCase):
    def test_select(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as name:
            d=Path(name)
            prepared=runpy.run_path(str(SRC/'stage.py'))['stage'](d/'source')
            exe=d/'run'
            sp.run(['clang++','-std=c++17','-Werror','-Wall','-Wextra','-fsanitize=address,undefined',
                    '-fno-pie','-no-pie','-I',prepared,Path(__file__).with_suffix('.cpp'),'-o',exe],check=True)
            sp.run([exe],check=True)
            src=(prepared/'decision.inc').read_text()
            self.assertIn('now-seen>=30*second',src)
            self.assertIn('now-session->offeredScan>=30*second',src)
            self.assertIn('yw_same(session->lastScan,session->cursor.request.key)',src)
            self.assertIn('session->menu.clear();',(prepared/'leave-guest.inc').read_text())


if __name__=='__main__':
    unittest.main()
