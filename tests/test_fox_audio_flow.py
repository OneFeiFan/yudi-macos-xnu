#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pinned two-process playback from the real HAL writer to the staged REC pair."""
import argparse
import json
import os
import re
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]
ARC=runpy.run_path(str(ROOT/'tools/boot-native/audio-host/build.py'))
HAL=runpy.run_path(str(ROOT/'tests/test_fox_audio_hal.py'))


def replay(src,plist):
    out=ROOT/'out/rec-audio-drift'
    out.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out) as td:
        w=Path(td)
        record=HAL['callbacks'](w,src,plist)
        # Keep real HAL property handlers intact. Only the Linux test's
        # selector identities are synthetic. The SDK build checks the ABI.
        text=(w/'XnuAudio.c').read_text()
        section=text[text.index('// ---- properties'):text.index('// ---- IO')]
        section+=text[text.index('static OSStatus initialize('):text.index('static OSStatus createDevice(')]
        declared=(ROOT/'tests/test_fox_audio_io.h').read_text()+(ROOT/'tests/test_fox_audio_controls.h').read_text()
        names=set(re.findall(r'\bkAudio\w+',section))-set(re.findall(r'\bkAudio\w+',declared.partition('#include "hal-controls.inc"')[0]))
        selectors='enum { testSelector = 100, '+', '.join(sorted(names))+' };\n'
        (w/'hal-controls.inc').write_text(selectors+section)
        _,overlay=ARC['stage'](w)
        print(json.dumps(dict(upstream=record['upstream'],overlay=overlay),indent=2),flush=True)
        (w/'tests').mkdir()
        for file in ('test_fox_audio_session.h','test_fox_audio_sink.h','test_fox_audio_flow_reader.c'):
            copy2(ROOT/'tests'/file,w/'tests')
        cc=['cc','-std=gnu11','-O1','-g','-pthread','-Wall','-Wextra','-Werror',
            '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie']
        sp.run([*cc,'-I',w,'-Wno-unused-parameter',ROOT/'tests/test_fox_audio_flow_writer.c',
                '-lm','-o','writer'],cwd=w,check=True)
        sp.run([*cc,'-I/usr/include/libdrm','-Ivendor/anland/common',
                'tests/test_fox_audio_flow_reader.c','vendor/anland/common/socket_utils.c',
                '-o','reader'],cwd=w,check=True)
        sp.run([w/'reader',w/'writer'],cwd=w,check=True,timeout=16,
               env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('--plist',type=Path)
    args=p.parse_args()
    replay(args.source,args.plist)
