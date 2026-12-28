# SPDX-License-Identifier: MIT
"""A -> LEAVE -> B through the pinned desktop WCL harness. No radio or I/O Kit."""
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT / 'tools/boot-menu/wifi'
OUT = ROOT / 'out/rec-switch-guest'


class GuestSwitch(unittest.TestCase):
    def test_switch(self):
        OUT.mkdir(parents=True, exist_ok=True)
        runner = runpy.run_path(str(ROOT / 'tests/test_fox_desktop_wifi.py'))['DesktopWireless']
        # Reuse the desktop harness' real station, setter, host slot, synthetic
        # privilege checks and workloop. Substitute only the scenario and stage.
        old = os.environ.get('YUDI_SWITCH_BEFORE') == '1'
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            view = Path(tmp)
            tests = view / 'tests'
            tests.mkdir()
            for f in (ROOT / 'tests').glob('fox_wifi*'):
                if f.is_file():
                    (tests / f.name).symlink_to(f)
            inc = tests / 'test_fox_desktop_wifi.inc'
            inc.write_text(('#define BEFORE_SWITCH 1\n' if old else '') +
                           (ROOT / 'tests/test_fox_wifi_switch_guest.inc').read_text())
            desk = view / 'tools/boot-menu/wifi/desktop'
            desk.mkdir(parents=True)
            (desk / 'candidate.h').symlink_to(WIFI / 'desktop/candidate.h')
            (desk / 'stage.py').symlink_to(WIFI / ('desktop' if old else 'switch/guest') / 'stage.py')
            runner.test_menu_choice.__globals__['ROOT'] = view
            with patch.dict(os.environ, {'YUDI_DESKTOP_SANITIZE': '1'}):
                runner('test_menu_choice').test_menu_choice()


if __name__ == '__main__':
    unittest.main()
