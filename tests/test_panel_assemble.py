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

    def test_current_station_program(self):
        with tempfile.TemporaryDirectory() as d:
            kit, new = Path(d)/'kit', Path(d)/'new'
            (kit/'rec-wifi').mkdir(parents=True)
            old = kit/'rec-wifi/wpa_supplicant'
            old.write_bytes(b'old')
            pins = {'rec-wifi/wpa_supplicant': sha256(b'old').hexdigest()}
            for content in (None, b'from before'):
                if content:
                    new.write_bytes(content)
                with self.assertRaisesRegex(ValueError, 'current wpa_supplicant'):
                    TOOL['station'](kit, pins, '', new)
            new.write_bytes(b'.. SCAN passive=1 ..')
            want = sha256(new.read_bytes()).hexdigest()
            probe = TOOL['station'](kit, pins, 'check '+pins['rec-wifi/wpa_supplicant'], new)
            self.assertEqual((probe, pins['rec-wifi/wpa_supplicant'], old.read_bytes()), ('check '+want, want, new.read_bytes()))

    def test_shared_drivers_need_both_sides(self):
        shared, line = TOOL['shared_probe'], 'echo "FKI_REC_CPU cpus=$rec_cpus cpu_first=$rec_first"\n'
        self.assertEqual(shared(line, b'', b''), line)
        probe = 'set -- cpus=8\n'+line+'echo "$*"\n'
        host, guest, want = b'', b'', 'cpus=8'
        for option, driver, _ in TOOL['SHARED']:
            h, g = f'x parmtype={option}:bool\0'.encode(), f'org.xnulinux.driver.{driver}'.encode()
            for pair in ((h, b''), (b'', g)):
                with self.assertRaisesRegex(ValueError, 'only one'):
                    shared(line, *pair)
            host, guest, want = host+h, guest+g, want+f' {option}=1'
            out = sp.run(['sh', '-c', shared(probe, host, guest)], env={'rec_cpus': '8', 'rec_first': '0'}, capture_output=True, text=True, check=True).stdout
            self.assertEqual(out.splitlines()[-1], want)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            shared(shared(line, host, guest), host, guest)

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
