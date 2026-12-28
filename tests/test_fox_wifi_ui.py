# SPDX-License-Identifier: MIT
"""Foreground decisions and isolated source overlay. Does not launch AppKit."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
UI=ROOT/'tools/boot-menu/wifi/desktop/ui'
OUT=ROOT/'out/rec-wifi-ui'


class DesktopPrompt(unittest.TestCase):
    def test_session(self):
        OUT.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            p=Path(tmp)
            project=runpy.run_path(str(UI/'build.py'))['project']
            project(p)
            with self.assertRaises(ValueError):
                project(p)
            src=(p/'Choice.m').read_text()
            self.assertEqual(src.count('int main(void)'),1)
            self.assertIn('#include "review.inc"',src)
            subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-O1',
                            '-fsanitize=address,undefined','-fno-sanitize-recover=all',
                            '-no-pie','-I',p,ROOT/'tests/test_fox_wifi_ui.c',
                            '-o',p/'test'],check=True,timeout=30)
            subprocess.run([p/'test'],check=True,timeout=5)


if __name__=='__main__':
    unittest.main()
