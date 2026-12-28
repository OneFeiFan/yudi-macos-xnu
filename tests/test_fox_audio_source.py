#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Explicit offline SND1 replay. Pass a pinned source tree or its local Git repository."""
import argparse
import hashlib
import os
import runpy
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
XNULINUX = 'e1aacf6ce3018139ac3457b0e540056818fd3af1'
INPUTS = {
    'XnuAudio.c': 'a3eb45f4a312809182cc4d189185e2422224f0212cecffc16a2db219903dc949',
    'xnu-sound.h': '38532559b8ac0244806100e4b6cc5dbb3058ecc8c83c28b37a4023245c1a56d6',
}
GIT = dict(os.environ, GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='file',
           GIT_NO_REPLACE_OBJECTS='1', GIT_TERMINAL_PROMPT='0')


def pinned(tree, name):
    rel = 'tools/hosted/xnu-sound/' + name
    if (tree/rel).is_file():
        data = (tree/rel).read_bytes()
    else:
        data = sp.check_output(['git', '-C', tree, 'cat-file', 'blob', XNULINUX+':'+rel], env=GIT)
    if hashlib.sha256(data).hexdigest() != INPUTS[name]:
        raise ValueError('unexpected upstream input: '+rel)
    return data


def replay(tree):
    out = ROOT/'out/rec-audio-source'
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as tmp:
        w = Path(tmp)
        # Compile the exact upstream callback in a separate test process.
        # Neither Apple's frameworks nor an application recording are involved.
        data = pinned(tree, 'XnuAudio.c')
        start = data.index(b'static OSStatus doIO(')
        end = data.index(b'static OSStatus ioNothing(', start)
        (w/'doIO.inc').write_bytes(data[start:end])
        (w/'xnu-sound.h').write_bytes(pinned(tree, 'xnu-sound.h'))
        print('AFK-surf/xnulinux', XNULINUX, 'doIO sha256', hashlib.sha256(data[start:end]).hexdigest(), flush=True)
        flags = ['-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-g',
                 '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie']
        sp.run(['cc', *flags, '-I', w, '-Wno-unused-parameter', 'tests/test_fox_audio_writer.c',
                '-o', w/'writer', '-lm'], cwd=ROOT, check=True)
        sp.run(['cc', *flags, '-pthread', '-I/usr/include/libdrm', '-Ivendor/anland/common',
                'tests/test_fox_audio_source.c', 'vendor/anland/common/socket_utils.c',
                '-o', w/'replay'], cwd=ROOT, check=True)
        sp.run([w/'replay', w/'writer'], cwd=ROOT, check=True, timeout=20,
               env=dict(os.environ, ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))


def check_bridge(kit, output=ROOT/'out/rec-audio-source'):
    # Link a disposable probe only. Do not rebuild or run the bridge.
    helpers = runpy.run_path(str(ROOT/'tools/boot-menu/build-input-bridge.py'))
    symbols = runpy.run_path(str(ROOT/'tools/boot-menu/check-runtime.py'))['symbols']
    with TemporaryDirectory(dir=output) as tmp:
        w = Path(tmp)
        digest = helpers['runtime'](kit, w)
        lib = w/'lib'
        probe = w/'abi-probe.so'
        sp.run(['aarch64-linux-gnu-gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                '-O2', '-fPIC', '-shared', '-Wl,-z,defs', '-Ivendor/anland/common',
                '-Isource/graphics/display-bridge', 'tests/test_fox_audio_bridge.c',
                '-L'+str(lib), '-Wl,-rpath-link,'+str(lib), '-l:libdisplay_producer.so',
                '-l:libc.so.6', '-o', probe], cwd=ROOT, check=True)
        imports, _ = symbols(probe)
        required = {'anland_device_audio_fd', 'anland_device_set_pre_release_cb'}
        clock = {'pthread_create', 'pthread_join', 'eventfd', 'poll', 'munmap'}
        names = {symbol.partition('@')[0] for symbol in imports}
        # On AArch64 the stack guard is supplied by the dynamic loader.
        guard = {'__stack_chk_guard@GLIBC_2.17'} & imports
        missing = (imports - required - guard) - symbols(lib/'libc.so.6')[1]
        missing |= guard - symbols(lib/helpers['LOADER'])[1]
        if not clock <= names or missing:
            raise ValueError('missing or incompatible timed playback imports: '+str((clock - names) | missing))
        if not required <= imports or not required <= symbols(lib/'libdisplay_producer.so')[1]:
            raise ValueError('missing Anland playback or lifetime hook')
        if not helpers['dependencies'](probe) <= helpers['LIBS']:
            raise ValueError('unexpected dependencies')
        print('ARM64 link-only: audio_fd, independent worker and pre_release matched, host bundle', digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xnulinux', type=Path, help='local pinned AFK-surf/xnulinux source')
    parser.add_argument('--host-kit', type=Path, help='also cross-link a local B13 ABI probe')
    args = parser.parse_args()
    replay(args.xnulinux.resolve())
    if args.host_kit:
        check_bridge(args.host_kit.resolve())
