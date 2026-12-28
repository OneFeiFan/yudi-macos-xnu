#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Public tests for GUI composition, history selection and stale service outputs."""
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
JOINT = HERE.parent/'tools/boot-menu/joint-day'
HOME = runpy.run_path(str(JOINT/'home/transition.py'))
PREPARE = runpy.run_path(str(JOINT/'selection.py'))
API, RAM = HOME['POLICY'], HOME['RAM']


class Pair(unittest.TestCase):
    def test_file_handoff_survives_policy_update(self):
        hdr, selector = API['controls']()
        self.assertIn(b'#include "pick.hpp"', hdr)
        self.assertEqual(hdr.count(b'p.result=p.serve(pid);'),1)
        self.assertEqual(hdr.count(b'yudi_pick::current().committed'),1)
        for failed in API['DAY']['REJECT']:
            self.assertIn(failed.encode(),hdr)
            self.assertIn(failed.encode(),selector)
        sp.run(['sh','-n'],input=HOME['script'](),check=True)
        with self.assertRaises(ValueError):
            PREPARE['verify_menu'](b'not a paired recovery', API)

    def test_cannot_reuse_current_selection_or_older_selector(self):
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            def select(sha):
                (directory/'candidate.conf').write_text(
                    f'revision=kit-{sha[:16]}\nlauncher_sha256={sha}\n')
            path = directory/'select-kit.sh'
            path.write_bytes(API['controls']()[1])
            for bad in (HOME['NOW'],*API['DAY']['REJECT']):
                select(bad[:16]+'0'*48)
                with self.assertRaises(ValueError):
                    PREPARE['verify_launcher'](directory,home=True)
            select(HOME['NEXT'])
            self.assertEqual(PREPARE['verify_launcher'](directory,home=True),HOME['NEXT'])
            path.write_bytes((JOINT.parents[1]/'installer/select-kit.sh').read_bytes())
            with self.assertRaises(ValueError):
                PREPARE['verify_launcher'](directory,home=True)

    def test_preflight_reply_lifetime(self):
        new = HOME['NEXT']
        out = sp.run(['sh'],input='getprop() { echo stopped; }\n'+RAM['generate'](launcher=new),
                     text=True,capture_output=True,timeout=4)
        self.assertEqual(out.returncode,22)
        self.assertEqual(RAM['parse_reply'](out.stdout,22,launcher=new)['reason'],'environment')
        with self.assertRaises(ValueError):
            RAM['parse_reply'](out.stdout,22)
        with self.assertRaises(ValueError):
            RAM['generate'](launcher=new[:8]+'0'*56)
        self.assertEqual(RAM['generate']().replace(HOME['NOW'],new).replace(HOME['NOW'][:8],new[:8]),
                         RAM['generate'](launcher=new))


if __name__=='__main__':
    unittest.main()
