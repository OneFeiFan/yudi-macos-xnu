# SPDX-License-Identifier: MIT
"""Exercise the WIFI-8 overlay, including the real patched station, offline."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
import os

ROOT=Path(__file__).resolve().parents[1]
WIFI=ROOT/'tools/boot-menu/wifi'


class Departure(unittest.TestCase):
    def test_depart(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out',prefix='rec-wifi-leave-test-') as d:
            out=Path(d)
            src=out/'tree'
            w=runpy.run_path(str(WIFI/'leave-stage.py'))['stage'](src)
            test=src/'tests/fox_wifi_lifecycle.cpp'
            data=test.read_text().replace('int main() {','#include "fox_wifi_leave.inc"\nint main() {')
            data=data.replace('    replay_workloop(provider);',
                              '    replay_workloop(provider);\n    clean();\n    replay_depart(provider);')
            test.write_text(data)
            opts=['-Wall','-Wextra','-Werror','-I',str(w)]
            if os.environ.get('YUDI_LEAVE_SANITIZE')=='1':
                opts+=['-O1','-fno-sanitize-recover=all','-fsanitize=address,undefined',
                       '-fno-omit-frame-pointer','-no-pie']
            subprocess.run(['cc','-std=c11',*opts,'-c',w/'scan-client.c','-o',out/'client.o'],
                           check=True,timeout=30)
            subprocess.run(['c++','-std=c++17',*opts,'-pthread','-DYUDI_WIFI_INTERFACE=1',
                           '-DYUDI_WIFI_HANDOFF=1','-DYUDI_WIFI_SKYWALK=1',test,out/'client.o',
                           '-o',out/'replay'],check=True,timeout=60)
            result=subprocess.run([out/'replay'],check=True,timeout=5,text=True,stdout=subprocess.PIPE)
            self.assertIn('WIFI-8 PASS:', result.stdout)
            print(result.stdout.rstrip())


if __name__=='__main__':
    unittest.main()
