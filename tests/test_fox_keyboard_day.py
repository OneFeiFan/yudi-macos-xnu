#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Synthetic single-report shortcuts across the actual resume, DATA and HID code."""
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT/'tools/boot-menu'
BASE = runpy.run_path(str(DIR/'input-resume/build.py'))
EDIT = runpy.run_path(str(ROOT/'tests/test_fox_edit.py'))
OUTPUT = ROOT/'out/rec-keyboard-day'


def part(text, start, end):
    offset = text.index(start)
    return text[offset:text.index(end,offset)]


def hid():
    source=(EDIT['INPUT']/'XnuInput.cpp').read_text()
    bridge=(EDIT['BRIDGE']/'mac-anland-fixed-shared.c').read_text()
    guest=EDIT['GUEST'].split('#ifdef YUDI_REC_ACCESSIBILITY',1)[0]+r'''
extern "C" void day_wire(int fd) {
    @mapping@
    wire[1]=fd;
    in_fd=memfd_create("synthetic",MFD_CLOEXEC);
    assert(in_fd>=0);
    bridge_keyboard_start(&keyboard,in_fd);
    drain();
}
extern "C" void day_report(unsigned mods,unsigned usage) {
    report(mods,usage);
}
'''
    guest=guest.replace('@table@',part(source,'const uint8_t hidToLinux','// QEMU hw/input'))
    guest=guest.replace('@mapping@',part(source,'for (unsigned usage = 0;', 'fKeyboard = makeDevice'))
    guest=guest.replace('@key@',part(source,'if (e.type == evKey && e.code < 0x100)',
                                    ' else if (e.type == evKey && e.code == btnTouch)'))
    return guest.replace('@route@',part(bridge,'if (ev.key.action == ANLAND_DEVICE_ACTION_DOWN ||','#else'))


class KeyboardDay(unittest.TestCase):
    def replay(self, before):
        OUTPUT.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUTPUT) as td:
            work=Path(td)
            if before:
                BASE['stage'](work)
            else:
                runpy.run_path(str(DIR/'keyboard-day/stage.py'))['stage'](work)
            (work/'tests').mkdir()
            replay=(ROOT/'tests/test_fox_input_resume.c').read_text()
            self.assertEqual(replay.count('int main(void)'),1)
            host=replay.replace('int main(void)','int unused_resume(void)')
            host+='\n'+(ROOT/'tests/fox_keyboard_day.c').read_text()
            (work/'tests/day.c').write_text(host)
            (work/'guest.cpp').write_text(hid())
            flags=['-g','-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
                   '-fno-sanitize-recover=all','-no-pie','-Ivendor/anland/common',
                   '-I/usr/include/libdrm','-I',EDIT['INPUT'],'-I',EDIT['BRIDGE']]
            def call(*args):
                subprocess.run(['nice','-n','15',*args],cwd=work,check=True,timeout=40,
                               env=dict(os.environ,TMPDIR=td,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))
            call('cc','-std=gnu11',*flags,'-DYUDI_REC_KEYBOARD=1','-DYUDI_REC_PEN=1',
                 '-DYUDI_REC_ACCESSIBILITY=1',*(['-DDAY_BEFORE'] if before else []),
                 '-c','tests/day.c','-o','day.o')
            call('g++','-std=gnu++17',*flags,'-c','guest.cpp','-o','guest.o')
            call('cc','-std=gnu11',*flags,'-c','vendor/anland/common/socket_utils.c','-o','socket.o')
            call('g++',*flags,'guest.o','day.o','socket.o','-Wl,--wrap=ioctl','-o','day')
            call(work/'day')

    @unittest.skipUnless(os.getenv('QEMU_AARCH64'),'supply qemu-aarch64-static for ARM64 boundary checks')
    def test_arm64_boundaries(self):
        OUTPUT.mkdir(mode=0o700,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUTPUT) as td:
            work=Path(td)
            runpy.run_path(str(DIR/'keyboard-day/stage.py'))['stage'](work)
            subprocess.run(['nice','-n','15','aarch64-linux-gnu-gcc','-std=gnu11','-O2','-Wall',
                            '-Wextra','-Werror','-static','-Itools/boot-native','-Ivendor/anland/common',
                            ROOT/'tests/fox_keyboard_day_order.c','-o','boundary'],cwd=work,check=True,
                           env=dict(os.environ,TMPDIR=td))
            subprocess.run([os.environ['QEMU_AARCH64'],work/'boundary'],cwd=work,check=True,timeout=5)

    def test_before(self):
        self.replay(True)

    def test_candidate(self):
        self.replay(False)


if __name__=='__main__':
    unittest.main()
