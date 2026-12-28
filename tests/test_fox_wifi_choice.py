# SPDX-License-Identifier: MIT
"""Build the same menu choice object as the independent recovery."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'tools/boot-menu/wifi/approve'

class Choice(unittest.TestCase):
    def test_grant(self):
        out=ROOT/'out/rec-wifi-choice'
        out.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as d:
            flags=['c++','-std=c++17','-O2','-Wall','-Wextra','-Werror','-I',FOLDER]
            subprocess.run([*flags,'-fsyntax-only','-x','c++','-'],input='#include "yudi-approve.hpp"\n',
                           text=True,check=True,cwd=d)
            subprocess.run([*flags,ROOT/'tests/fox_wifi_choice.cpp','-o','choice'],cwd=d,check=True)
            subprocess.run(['./choice'],cwd=d,check=True,timeout=5)

if __name__=='__main__':
    unittest.main()
