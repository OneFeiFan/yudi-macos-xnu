# SPDX-License-Identifier: MIT
"""Replay the vendor keyboard identity against the exact projected REC sources."""
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STAGE = runpy.run_path(str(ROOT/'tools/boot-menu/keyboard-dock/stage.py'))


class Dock(unittest.TestCase):
    def run_case(self, prepare, dock):
        with tempfile.TemporaryDirectory() as d:
            tree = Path(d)
            prepare(tree)
            exe = tree/'replay'
            sp.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-g',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie', f'-DDOCK={dock}',
                    '-I', tree/'tools/boot-native', '-I', tree/'vendor/anland/common',
                    ROOT/'tests/test_rec_keyboard_dock.c', '-o', exe], check=True)
            return sp.check_output([exe], text=True, cwd=tree)

    def test_before(self):
        self.assertIn('baseline drops', self.run_case(STAGE['DAY']['stage'], 0))

    def test_after(self):
        self.assertIn('KBD-DOCK OK', self.run_case(STAGE['stage'], 1))

    def test_native_still_ignores_virtual_touch(self):
        with tempfile.TemporaryDirectory() as d:
            tree = Path(d)
            record = STAGE['stage'](tree)
            native = (tree/STAGE['N']/'native.c').read_text()
            self.assertIn('c.bus==BUS_VIRTUAL) {close(fd);continue;}', native)
            self.assertEqual(record['keyboard_input'], STAGE['AFTER'])


if __name__ == '__main__':
    unittest.main()
