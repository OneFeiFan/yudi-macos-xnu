# SPDX-License-Identifier: MIT
"""Run the projected yudi channel table with alignment and buffer checks."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'tools/boot-menu/wifi/queue/channels'


class StationQueries(unittest.TestCase):
    def test_station_methods(self):
        out = ROOT/'out/rec-wifi-channel-tests'
        out.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp)
            wifi = runpy.run_path(str(SOURCE/'stage.py'))['stage'](work/'projected')
            code = (wifi/'station-probe.cpp').read_text()
            self.assertEqual(code.count((SOURCE/'station.inc').read_text()), 1)
            self.assertIn("488:'getOP_MODE', 490:'getSUPPORTED_CHANNELS'", (wifi/'controller-abi.py').read_text())
            binary = work/'check'
            subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',
                            '-fsanitize=address,undefined','-I',SOURCE,
                            Path(__file__).with_suffix('.cpp'), '-o', binary], check=True)
            subprocess.run([binary], check=True)


if __name__ == '__main__':
    unittest.main()
