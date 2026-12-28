#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
BUILD=runpy.run_path(str(ROOT/'tools/boot-menu/input-resume/build.py'))


class InputResume(unittest.TestCase):
    def replay(self,original=False,shortcut=False):
        out=ROOT/'out/rec-input-wake'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            w=Path(tmp)
            receipt=BUILD['stage'](w,original)
            print('original',original,'shortcut',shortcut,'native',receipt['native'],'keyboard',receipt['keyboard'],flush=True)
            (w/'tests').mkdir()
            src=Path('tests/test_fox_input_resume.c')
            copy2(ROOT/src,w/src)
            cc=['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror',
                '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                '-I/usr/include/libdrm','-Ivendor/anland/common','-DYUDI_REC_KEYBOARD=1',
                '-DYUDI_REC_PEN=1','-DYUDI_REC_ACCESSIBILITY='+str(int(shortcut))]
            if original:
                cc+=['-DORIGINAL']
            sp.run([*cc,src,'vendor/anland/common/socket_utils.c','-Wl,--wrap=ioctl','-o','demo'],
                   cwd=w,check=True)
            sp.run([w/'demo'],cwd=w,check=True,timeout=8,
                   env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))

    def test_original(self):
        self.replay(original=True)

    def test_candidate(self):
        self.replay()

    def test_optional_shortcut(self):
        self.replay(shortcut=True)


if __name__=='__main__':
    unittest.main()
