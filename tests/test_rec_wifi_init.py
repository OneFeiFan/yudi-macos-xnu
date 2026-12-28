#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Targeted offline replay of provider availability at the CoreCapture boundary."""
from hashlib import sha256
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
OUT = ROOT/'out/rec-wifi-init-1228'
FACTORY = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/queue/init/stage.py'))


def fixture(name, pin, end):
    raw = (HERE/name).read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError('check replay model '+name)
    src = raw.decode()
    return src[:src.index(end)]


class TestInit(unittest.TestCase):
    def test_loop_before_logger(self):
        old = fixture('test_fox_wifi_queue.cpp',
                      'd802649e0bb8c9ecd3c5bdab3261a7b2a58b3cc63116fb567ce4ff7867b1406a','int main()')
        base = fixture('test_fox_wifi_queue_logger.cpp',
                       '48c492cc3b7b79bdd959bba01cfdedb2dfd022a5c1a94c5998534fc65203d447',
                       'bool CCPipe::startPipe()')
        base = base.replace('struct IOService : OSObject {};', '''struct IOService : OSObject {
            virtual IO80211WorkQueue *getWorkLoop() const {return nullptr;}
        };''')
        base = base.replace('struct IO80211Controller {', '''struct IO80211Controller : IOService {
            virtual bool createWorkQueue()=0;
            virtual IO80211WorkQueue *getWorkQueue() const=0;
            virtual bool start(IOService *);
            virtual void stop(IOService *);''')
        combined = old.replace('"owner.inc"', '"queue-owner.inc"') + base.replace(
            '"reporter/reporter.inc"', '"queue-reporter.inc"').replace('"logger/capture.inc"','"queue-capture.inc"')
        OUT.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as td:
            for phase in ('before','after'):
                wifi=FACTORY['stage'](Path(td)/phase,before=phase=='before')
                src=(wifi/'controller-probe.cpp').read_text()
                at=src.index('    if (!provider || provider != getProvider() || !configured || station ||')
                condition=src[at:src.index('    if (getWorkLoop()) station =',at)]
                accessors=src[src.index('    bool createWorkQueue()'):src.index('    YwRadioBinding resumeBinding')]
                (wifi/'fixture.inc').write_text(combined)
                (wifi/'accessors.inc').write_text(accessors)
                (wifi/'start.inc').write_text(condition)
                exe=wifi/'replay'
                subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-O1','-no-pie',
                                '-fsanitize=address,undefined','-fno-sanitize-recover=all',
                                '-fno-omit-frame-pointer','-I',wifi,Path(__file__).with_suffix('.cpp'),
                                '-o',exe],check=True,timeout=60)
                env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:abort_on_error=1')
                subprocess.run([exe]+(['before'] if phase=='before' else []),env=env,check=True,timeout=10)


if __name__=='__main__':
    unittest.main()
