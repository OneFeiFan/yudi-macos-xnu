# SPDX-License-Identifier: MIT
"""Exercise the projected capability method and verify its output boundary."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CARD = ROOT / 'tools/boot-menu/wifi/queue/card'
OUT = ROOT / 'out/rec-wifi-card-tests'


class CardCapabilities(unittest.TestCase):
    def test_controller(self):
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            dest = Path(tmp)
            wifi = runpy.run_path(str(CARD/'stage.py'))['stage'](dest/'projected')
            unit = (wifi/'controller-probe.cpp').read_text()
            self.assertEqual(unit.count((CARD/'card.inc').read_text()), 1)
            self.assertEqual(unit.count('getCARD_CAPABILITIES('), 2)
            self.assertIn('apple80211_capability_data *) override;', unit)
            binary = dest/'check'
            subprocess.run(['clang++', '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-fsanitize=address,undefined', '-I', CARD,
                            Path(__file__).with_suffix('.cpp'), '-o', binary], check=True)
            subprocess.run([binary], check=True)


if __name__ == '__main__':
    unittest.main()
