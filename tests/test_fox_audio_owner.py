#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate the opt-in SND1 owner from local sources only. Never load a module."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
XN = ROOT/'source/xnulinux'
EX = XN/'fki-memory'
WIFI = ROOT/'tools/boot-menu/wifi'
AUDIO = ROOT/'tools/boot-native/audio-owner'
OUT = ROOT/'out/rec-audio-owner'
XNU_SHM = 'c73db079a71aac4e22dbea7813cbf1528d52ab6f7b9245f5ffac19db3f5faaaa'
BUILDER = 'a3c64c0a7a19027c5963ad9a2b1394f3d2e35ebfdee68bd11483086c7e5519f3'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def patch(folder, file):
    sp.run(['patch', '-s', '-p1', '--batch', '--forward', '--fuzz=0',
            '--no-backup-if-mismatch', '-i', file], cwd=folder, check=True)


def stage(root, wifi):
    target = root/'xnu-ko'
    shutil.copytree(XN/'xnu-ko', target)
    shutil.copytree(XN/'xnu-patches/include', root/'xnu-patches/include')
    for name in ('iosurface_import.h', 'shared_scanout.h'):
        shutil.copy2(XN/name, root)
    for name in ('xnu-ko.patch', 'host-service.patch'):
        patch(target, EX/name)
    for name in ('loan.h', 'host-loan.h', 'host-exchange.h', 'host-service.h'):
        shutil.copy2(EX/name, target)
    if wifi:
        patch(target, WIFI/'scan-host.patch')
        for name in ('scan-abi.h', 'scan-slot.h', 'scan-host.h'):
            shutil.copy2(WIFI/name, target)
    patch(target, AUDIO/'audio-host.patch')
    for name in ('audio-host.h', 'audio-abi.h', 'audio-state.h'):
        shutil.copy2(AUDIO/name, target)
    return target


def host(kernel, gpu):
    exports = [gpu/'host/Module.symvers', gpu/'scanout-provider/yudi-scanout/Module.symvers']
    for file in [kernel/'Module.symvers', *exports]:
        if not file.is_file():
            raise FileNotFoundError(file)
        print(file.name, digest(file), flush=True)
    env = dict(os.environ)
    env['PATH'] = env.get('LLVM14_BIN', '/usr/lib/llvm-14/bin')+':'+env['PATH']
    with TemporaryDirectory(dir=OUT) as td:
        m = stage(Path(td), True)
        sp.run(['make', '-j1', '-C', kernel, 'ARCH=arm64', 'LLVM=1', 'LLVM_IAS=1',
                'CROSS_COMPILE=aarch64-linux-gnu-', 'CLANG_TRIPLE=aarch64-linux-gnu-',
                'M='+str(m), 'CC=clang', 'AS=clang', 'GCC_TOOLCHAIN=/', 'ccflags-remove-y=',
                'KCFLAGS=-Wno-unused-but-set-variable',
                'KBUILD_EXTRA_SYMBOLS='+' '.join(str(f) for f in exports), 'modules'],
               check=True, env=env)
        elf = m/'xnu.ko'
        info = sp.check_output(['readelf', '-h', '-sW', elf], text=True)
        for label in ('AArch64', 'ra_map', 'ra_open', 'ra_close', 'ra_poll', 'rec_audio'):
            if label not in info:
                raise ValueError('missing '+label)
        print('opt-in xnu.ko', digest(elf))
        shutil.copy2(elf, OUT/elf.name)


def guest(sdk, tree):
    source = tree/'kexts/XnuShm/XnuShm.cpp'
    script = sdk/'scripts/build-native-kext.py'
    if digest(source) != XNU_SHM or digest(script) != BUILDER:
        raise ValueError('expected e1aacf6 XnuShm and the K27 native kext builder')
    with TemporaryDirectory(dir=OUT) as td:
        work = Path(td)
        shutil.copy2(source, work)
        patch(work, AUDIO/'XnuShm.patch')
        (work/'scripts').mkdir()
        local = work/'scripts'/script.name
        shutil.copy2(script, local)
        (work/'out/x12377').mkdir(parents=True)
        (work/'out/x12377/build').symlink_to(sdk/'out/x12377/build', target_is_directory=True)
        (work/'include').mkdir()
        (work/'include/linux64').symlink_to(XN/'xnu-patches/include', target_is_directory=True)
        sp.run(['python3', '-B', local, 'XnuShm', work/source.name,
                '-I', work/'include', '-I', AUDIO, '--obj', 'k27-obj'], cwd=work, check=True)
        obj = work/'out/x12377/native-kexts/XnuShm/XnuShm.o'
        symbols = sp.check_output(['llvm-nm-14', '-u', obj], text=True)
        if '_linux64_hook' not in symbols or '_linux64_shm_publish' in symbols:
            raise ValueError('wrong Linux64 binding')
        print('opt-in XnuShm.o', digest(obj))
        shutil.copy2(obj, OUT/obj.name)


def check_imports(kernel):
    def table(path, option):
        listing = sp.check_output(['llvm-nm-14', option, path], text=True)
        return {line.split()[-1] for line in listing.splitlines() if line.strip()}
    obj = OUT/'XnuShm.o'
    need = table(obj, '-u')
    missing = need - table(kernel, '--defined-only')
    if missing or not {'_kauth_cred_get', '_kauth_cred_getuid', '_linux64_hook'} <= need:
        raise ValueError('unexpected guest imports: '+str(sorted(missing)[:10]))
    print('XnuShm.o', digest(obj), 'kernel', digest(kernel),
          'import names matched', len(need), 'not a KC link')


class AudioOwner(unittest.TestCase):
    def test_owner(self):
        OUT.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=OUT) as td:
            p = Path(td)
            for wifi in (False, True):
                stage(p/str(wifi), wifi)
            sp.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-g',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-no-pie',
                    '-I', AUDIO, '-I', XN/'xnu-ko', '-I', XN/'xnu-patches/include',
                    ROOT/'tests/test_fox_audio_owner.c', '-o', p/'owner'], check=True)
            sp.run([p/'owner'], check=True, timeout=10)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--host', nargs=2, type=Path, metavar=('KERNEL_OUT', 'GRAPHICS_SYMVERS'))
    ap.add_argument('--guest', nargs=2, type=Path, metavar=('GUEST_SDK', 'XNULINUX'))
    ap.add_argument('--symbols', type=Path, metavar='KERNEL_MACHO')
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if args.host:
        host(*(p.resolve() for p in args.host))
    if args.guest:
        guest(*(p.resolve() for p in args.guest))
    if args.symbols:
        check_imports(args.symbols.resolve())
    if not (args.host or args.guest or args.symbols):
        unittest.main(argv=[__file__])
