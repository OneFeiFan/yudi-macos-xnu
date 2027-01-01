# SPDX-License-Identifier: MIT
"""The direct display kit is put together over an older one. What the current
launcher calls has to come along with it."""
from hashlib import sha256
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = runpy.run_path(str(ROOT/'tools/boot-menu/panel/assemble.py'), run_name='tool')
LAUNCH = ROOT/'tools/gpu-native/launch'


class Assemble(unittest.TestCase):
    def kit(self, d):
        kit = Path(d)
        (kit/'rec').mkdir()
        for name in ('yudi-recovery.sh', 'yudi-frames.sh'):
            shutil.copy(LAUNCH/name, kit/'rec')
        shutil.copy(LAUNCH/'start-main.sh', kit)
        (kit/'rec/yudi-bt.sh').write_text('#!/system/bin/sh\ncase "$1" in start|stop) ;; *) exit 2 ;; esac\n')
        return kit

    def test_scripts_fit_the_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            kit, pins = self.kit(d), {'rec/yudi-bt.sh': 'old', 'rec/yudi-bt': 'binary'}
            TOOL['carry'](kit, pins)
            TOOL['launch'](kit)
            for f in ('start-main.sh', 'rec/yudi-recovery.sh', 'rec/yudi-frames.sh', 'rec/yudi-bt.sh'):
                sp.run(['sh', '-n', kit/f], check=True)
            self.assertEqual(pins, {'rec/yudi-bt.sh': sha256((kit/'rec/yudi-bt.sh').read_bytes()).hexdigest(), 'rec/yudi-bt': 'binary'})
            start = (kit/'start-main.sh').read_text()
            # Each accessory with the command it is started by.
            action = dict(re.findall(r'if \[ "\$accessory" = (\w+) \]; then action=(\w+)', start))
            self.assertEqual(action, {'bt': 'keep'})
            for name in re.search(r'for accessory in ([\w ]+); do', start)[1].split():
                source = {'bt': kit/'rec/yudi-bt.sh', 'keyboard': ROOT/'tools/boot-menu/keyboard/yudi-keyboard.sh'}[name].read_text()
                case = source[source.rindex('case "${1:-}" in'):]
                self.assertRegex(case, rf'(?m)^\s*(\w+\|)*{action.get(name, "start")}(\|\w+)*\)', name)

    def test_refuses_a_kit_without_the_script(self):
        with tempfile.TemporaryDirectory() as d:
            kit = self.kit(d)
            with self.assertRaisesRegex(ValueError, 'missing in base'):
                TOOL['carry'](kit, {})
            (kit/'rec/yudi-bt.sh').unlink()
            with self.assertRaisesRegex(ValueError, 'missing in base'):
                TOOL['carry'](kit, {'rec/yudi-bt.sh': 'old'})


if __name__ == '__main__':
    unittest.main()
