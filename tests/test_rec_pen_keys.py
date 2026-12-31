#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The side keys from Bluetooth in the pen's frames."""
import subprocess as sp
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class PenKeys(unittest.TestCase):
    def test_frames(self):
        with TemporaryDirectory() as d:
            sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-I', ROOT/'tools/boot-native',
                    '-I', ROOT/'vendor/anland/common', '-o', d+'/test', ROOT/'tests/test_rec_pen_keys.c'], check=True)
            self.assertIn('SIDE_KEYS ok', sp.run([d+'/test', d+'/keys'], check=True, capture_output=True, text=True).stdout)


if __name__ == '__main__':
    unittest.main()
