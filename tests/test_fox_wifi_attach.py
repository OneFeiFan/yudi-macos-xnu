# SPDX-License-Identifier: MIT
"""Offline projection and delayed registration replay, leaving WIFI-8 unchanged."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
WIFI=ROOT/'tools/boot-menu/wifi'


class Attachment(unittest.TestCase):
    def test_attach(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out',prefix='rec-wifi-attach-test-') as d:
            out=Path(d)
            src=out/'tree'
            w=runpy.run_path(str(WIFI/'attach-stage.py'))['stage'](src)
            test=src/'tests/fox_wifi_lifecycle.cpp'
            data=test.read_text().replace('static bool failDescriptor;',
                                          'static bool failDescriptor,stackOn=true,phantomBSD;')
            data=data.replace('return registeredBSD && !zeroBSD ?',
                              'return phantomBSD || (registeredBSD && !zeroBSD) ?')
            data=data.replace('    bool initBSDInfo(','''    bool stackEnabled() {
        assert(registeredBSD && !zeroBSD);
        return stackOn;
    }
    bool initBSDInfo(''')
            data=data.replace('int main() {','''#include "fox_wifi_leave.inc"
#include "fox_wifi_attach.inc"
int main() {
    if (std::getenv("YUDI_ATTACH_REPLAY")) {
        IOService endpoint;
        replay_attachment(endpoint);
        clean();
        // Also confirm the preceding physical-leave protocol still works.
        replay_depart(endpoint);
        clean();
        return 0;
    }''')
            test.write_text(data)
            opts=['-Wall','-Wextra','-Werror','-I',str(w)]
            if os.environ.get('YUDI_ATTACH_SANITIZE')=='1':
                opts+=['-O1','-fno-sanitize-recover=all','-fsanitize=address,undefined',
                       '-fno-omit-frame-pointer','-no-pie']
            subprocess.run(['cc','-std=c11',*opts,'-c',w/'scan-client.c','-o',out/'client.o'],
                           check=True,timeout=30)
            subprocess.run(['c++','-std=c++17',*opts,'-pthread','-DYUDI_WIFI_INTERFACE=1',
                           '-DYUDI_WIFI_HANDOFF=1','-DYUDI_WIFI_SKYWALK=1',test,out/'client.o',
                           '-o',out/'replay'],check=True,timeout=60)
            result=subprocess.run([out/'replay'],env=dict(os.environ,YUDI_ATTACH_REPLAY='1'),
                                  check=True,timeout=5,text=True,stdout=subprocess.PIPE)
            self.assertIn('WIFI-9 PASS:', result.stdout)
            self.assertIn('WIFI-8 PASS:', result.stdout)
            print(result.stdout.rstrip())


if __name__=='__main__':
    unittest.main()
