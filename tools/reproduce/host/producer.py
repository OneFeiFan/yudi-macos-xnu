#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the REC Anland runtime using the native Noble ARM64 compiler under QEMU."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import runpy
import shlex
import subprocess as sp

HERE = Path(__file__).resolve().parent
HOST = runpy.run_path(str(HERE/'build.py'))


def unpack(pool, work):
    root, runner = work/'root', work/'runner'
    for line in (HERE/'producer.sha256').read_text().splitlines():
        digest, name = line.split('  ', 1)
        package = pool/Path(name).name
        if package.is_symlink() or sha256(package.read_bytes()).hexdigest() != digest:
            raise ValueError('unexpected compiler package '+name)
        dest = runner if name.endswith('_amd64.deb') else root
        sp.run(['dpkg-deb', '-x', package, dest], check=True)
    for name in ('lib', 'bin'):
        if not (root/name).exists():
            (root/name).symlink_to('usr/'+name)
    return root, runner


def build(inputs, pool, work):
    work.mkdir()
    root, runner = unpack(pool, work)
    qemu = runner/'usr/bin/qemu-aarch64'
    gcc = root/'usr/bin/aarch64-linux-gnu-gcc-13'
    wrappers = work/'bin'
    wrappers.mkdir()
    # GCC's subprocesses need the same interpreter. Keep the host binfmt,
    # PATH, loader and compiler installation untouched.
    for name, binary in {
        'cc1': 'libexec/gcc/aarch64-linux-gnu/13/cc1',
        'as': 'bin/aarch64-linux-gnu-as',
        'collect2': 'libexec/gcc/aarch64-linux-gnu/13/collect2',
        'ld': 'bin/aarch64-linux-gnu-ld.bfd',
    }.items():
        path = wrappers/name
        cmd = shlex.join([str(qemu), str(root/'usr'/binary)])
        path.write_text('#!/bin/sh\nexec '+cmd+' "$@"\n')
        path.chmod(0o700)
    src = work/'src'
    src.mkdir()
    archive = work/'source.tar'
    sp.run(['git', '-C', inputs/'anland', 'archive', '--output', archive, HOST['ANLAND'],
            'libdisplay_producer', 'common'], check=True)
    sp.run(['tar', '-xf', archive, '-C', src], check=True)
    spec = HERE/'sysroot.sha256'
    if HOST['digest'](spec) != HOST['SYSROOT']:
        raise ValueError('unexpected host sysroot manifest')
    sp.run(['sha256sum', '--quiet', '-c', spec], cwd=inputs, check=True)
    inc, lib = inputs/'include', inputs/'lib'
    producer = src/'libdisplay_producer'
    output = work/'build'
    output.mkdir()
    env = dict(PATH=f'{wrappers}:/usr/bin:/bin', TMPDIR=str(output),
               LD_LIBRARY_PATH=str(runner/'usr/lib/x86_64-linux-gnu'),
               QEMU_LD_PREFIX=str(root), LC_ALL='C')
    cc = [qemu, gcc, f'--sysroot={root}', f'-B{wrappers}/', f'-B{root}/usr/lib/gcc/aarch64-linux-gnu/13/']
    # Match Anland's producer.cmake followed by the presentation.cmake objects.
    core = ('display_producer', 'anland_audio', 'anland_camera', 'anland_device',
            'anland_buffer_registry', '../common/socket_utils')
    presentation = ('anland_present', 'anland_scene', 'anland_scene_legacy',
                    'anland_pacing', 'anland_de_backend', 'anland_window_map')

    def compile_source(name):
        obj = Path(name).name+'.o'
        flags = (['-I', producer/'../common', '-isystem', inc/'pipewire-0.3',
                  '-isystem', inc/'spa-0.2', '-Ddisplay_producer_EXPORTS', '-D_REENTRANT']
                 if name in core else ['-Wall', '-Wextra'])
        sp.run([*cc, '-fPIC', '-std=gnu11', '-I', producer, *flags, '-c',
                producer/(name+'.c'), '-o', obj], check=True, cwd=output, env=env)
        return obj

    with ThreadPoolExecutor(max_workers=12) as jobs:
        objects = list(jobs.map(compile_source, core+presentation))
    library = 'libdisplay_producer.so'
    sp.run([*cc, '-fPIC', '-shared', '-Wl,-soname,'+library, '-o', library,
            *objects, lib/'libpipewire-0.3.so.0'], check=True, cwd=output, env=env)
    return output/library
