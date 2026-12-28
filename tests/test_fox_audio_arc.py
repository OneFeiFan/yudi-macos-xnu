#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile against exactly the transient ARC overlay, not the default host."""
import os
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
BUILD=runpy.run_path(str(ROOT/'tools/boot-native/audio-host/build.py'))


class AudioBridge(unittest.TestCase):
    def test_switch(self):
        out=ROOT/'out/rec-audio-switch'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            w=Path(tmp)
            BUILD['stage'](w)
            (w/'tests').mkdir()
            for f in ('test_fox_audio_sink.h','test_fox_audio_session.h','test_fox_audio_switch.c'):
                copy2(ROOT/'tests'/f,w/'tests')
            sp.run(['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common','tests/test_fox_audio_switch.c',
                    'vendor/anland/common/socket_utils.c','-o','switch-test'],cwd=w,check=True)
            sp.run(['cc','-std=gnu11','-O1','-Wall','-Wextra','-Werror','-DYUDI_TEST_AUDIO_LEGACY',
                    '-Ivendor/anland/common','-I',ROOT/'tools/boot-native','tests/test_fox_audio_switch.c',
                    '-o','legacy-test'],cwd=w,check=True)
            sp.run([w/'legacy-test'],cwd=w,check=True,timeout=5)
            sp.run([w/'switch-test'],cwd=w,check=True,timeout=18,
                   env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))

    def test_session(self):
        out=ROOT/'out/rec-audio-drift'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            w=Path(tmp)
            _,patched=BUILD['stage'](w)
            bridge=(w/BUILD['BRIDGE']/'mac-anland-fixed-shared.c').read_text()
            self.assertLess(bridge.index('arc_pump('),bridge.index('if (!has_target)\n            goto poll_input'))
            self.assertLess(bridge.index('arc_detach(&arc);\n    if (!gpu_display_release'),
                            bridge.index('if (!gpu_display_release'))
            self.assertEqual(len(patched),6)
            (w/'tests').mkdir()
            for f in ('test_fox_audio_sink.h','test_fox_audio_session.h','test_fox_audio_arc.c'):
                copy2(ROOT/'tests'/f,w/'tests')
            copy2(ROOT/'tests/test_fox_audio_drift.c',w/'tests')
            sp.run(['cc','-std=gnu11','-O2','-g','-Wall','-Wextra','-Werror',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-Ivendor/anland/common','tests/test_fox_audio_drift.c','-o','drift-test'],cwd=w,check=True)
            sp.run([w/'drift-test'],cwd=w,check=True,timeout=12,
                   env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))
            sp.run(['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common','tests/test_fox_audio_arc.c',
                    'vendor/anland/common/socket_utils.c','-o','arc-test'],cwd=w,check=True)
            sp.run([w/'arc-test'],cwd=w,check=True,timeout=12,
                   env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))


if __name__ == '__main__':
    unittest.main()
