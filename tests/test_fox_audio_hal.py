#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay patched XnuAudio callback bodies against a real timed slot-4 worker."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT/'tools/boot-native/audio-hal/build.py'))


def callbacks(work, source, plist):
    evidence = BUILD['stage'](source, work, plist)
    print('patched HAL', evidence['patched'], 'manifest', evidence['plist'], flush=True)
    text = (work/'XnuAudio.c').read_text()
    def section(a,b):
        return text[text.index(a):text.index(b)]
    callbacks = section('enum { kDevice', 'static AudioStreamBasicDescription format(')
    callbacks += section('static struct xnu_sound *gShared;', '// ---- properties')
    callbacks += section('static OSStatus startIO(', 'static OSStatus willDo(')
    callbacks += section('static OSStatus doIO(', 'static OSStatus ioNothing(')
    (work/'hal-io.inc').write_text(callbacks)
    return evidence


def replay(source, plist):
    out = ROOT/'out/rec-audio-hal'
    out.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        callbacks(work, source, plist)
        cc = ['cc','-pthread','-std=gnu11','-Wall','-Wextra','-Werror','-g','-O1','-no-pie',
              '-fsanitize=address,undefined','-fno-sanitize-recover=all']
        sp.run([*cc,'-Wno-unused-parameter','-I',work,'tests/test_fox_audio_hal_writer.c',
                '-o',work/'writer','-lm'],cwd=ROOT,check=True)
        sp.run([*cc,'-I/usr/include/libdrm','-Ivendor/anland/common','tests/test_fox_audio_hal_reader.c',
                'vendor/anland/common/socket_utils.c','-o',work/'reader'],cwd=ROOT,check=True)
        sp.run([work/'reader',work/'writer'],cwd=ROOT,check=True,timeout=16,
               env=dict(os.environ,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path)
    p.add_argument('--plist', type=Path)
    args = p.parse_args()
    replay(args.source, args.plist)
