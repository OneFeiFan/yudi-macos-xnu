#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare a private XnuAudio candidate. Cross compile the object, or link with Xcode on macOS."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import plistlib
from shutil import copy2
import struct
import subprocess as sp
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
REV = 'e1aacf6ce3018139ac3457b0e540056818fd3af1'
INPUTS = {
    'XnuAudio.c': 'a3eb45f4a312809182cc4d189185e2422224f0212cecffc16a2db219903dc949',
    'xnu-sound.h': '38532559b8ac0244806100e4b6cc5dbb3058ecc8c83c28b37a4023245c1a56d6',
    'Info.plist': '3915eb5fecab961d59ddf6369cee47d097473d540a6bc1a923d603575e74a94d',
}
TYPE = '443ABAB8-E7B3-491A-B985-BEB9187030DB'
FLAGS = ['-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter']


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stage(source, work, plist=None):
    """Copy only pinned public inputs. The upstream checkout remains read-only."""
    for name, sha in INPUTS.items():
        src = plist if name == 'Info.plist' and plist else source/name
        dst = work/name
        copy2(src, dst)
        if digest(dst) != sha:
            raise ValueError('unexpected AFK-surf/xnulinux input: '+name)
    with (HERE/'XnuAudio.patch').open('rb') as stream:
        sp.run(['patch', '-s', '-p1', '-F0'], stdin=stream, cwd=work, check=True)
    path = work/'Info.plist'
    info = plistlib.loads(path.read_bytes())
    factory, = info['CFPlugInTypes'][TYPE]
    if (info['CFPlugInFactories'] != {factory:'XnuAudio_Create'} or
            info['AudioServerPlugIn_IOKitUserClients'] != ['XnuShmUserClient'] or
            info['CFBundleExecutable'] != 'XnuAudio' or info['CFBundlePackageType'] != 'BNDL'):
        raise ValueError('unexpected HAL driver identity')
    # AudioServerPlugIn.h: match only a published service. No extra user clients,
    # Mach services, network access, capture or auto-install step.
    info['AudioServerPlugIn_LoadingConditions'] = {'IOService Matching':[{'IOProviderClass':'XnuShm'}]}
    path.write_bytes(plistlib.dumps(info))
    return dict(upstream=REV, inputs=INPUTS, patch=digest(HERE/'XnuAudio.patch'),
                patched=digest(work/'XnuAudio.c'), plist=digest(path))


def check_arch(file, kind):
    magic, cpu, subtype, file_type = struct.unpack_from('<4I', file.read_bytes())
    if (magic, cpu, subtype & 0xffffff, file_type) != (0xfeedfacf, 0x100000c, 2, kind):
        raise ValueError('expected a thin arm64e '+('object' if kind == 1 else 'bundle'))


def build(source, output, sdk, plist, clang, nm):
    if ROOT/'out' not in output.parents:
        raise ValueError('choose a fresh path under out/')
    if not sdk and sys.platform != 'darwin':
        raise ValueError('bundle linking needs macOS and Xcode, or pass --sdk to compile just the object')
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(dir=output.parent) as td:
        work = Path(td)
        evidence = stage(source, work, plist)
        result = work/'result'
        result.mkdir(mode=0o700)
        if sdk:
            artifact = result/'XnuAudio.o'
            command = [clang, '-target', 'arm64e-apple-macos26.0', '-isysroot', sdk,
                       '-c', *FLAGS, 'XnuAudio.c', '-o', artifact]
            nm_command = [nm]
            copy2(work/'Info.plist', result/'Info.plist')
            evidence.update(stage='arm64e object only', sdk=sdk.name)
        else:
            contents = result/'XnuAudio.driver/Contents'
            (contents/'MacOS').mkdir(parents=True)
            artifact = contents/'MacOS/XnuAudio'
            copy2(work/'Info.plist', contents/'Info.plist')
            command = ['xcrun', '--sdk', 'macosx', 'clang', '-arch', 'arm64e', '-bundle', *FLAGS,
                       '-mmacosx-version-min=26.0', '-Wl,-exported_symbol,_XnuAudio_Create',
                       '-framework', 'CoreAudio', '-framework', 'CoreFoundation', '-framework', 'IOKit',
                       'XnuAudio.c', '-o', artifact]
            nm_command = ['xcrun', 'nm']
            evidence.update(stage='arm64e bundle, not installed',
                            sdk=sp.check_output(['xcrun','--sdk','macosx','--show-sdk-version'],text=True).strip())
        sp.run(command, cwd=work, check=True)
        check_arch(artifact, 1 if sdk else 8)
        symbols = sp.check_output([*nm_command, '-g', artifact], text=True)
        if not any(line.endswith(' T _XnuAudio_Create') for line in symbols.splitlines()):
            raise ValueError('missing plug-in factory export')
        imports = set(sp.check_output([*nm_command, '-uj', artifact], text=True).split())
        for name in ('IOServiceOpen', 'IOConnectMapMemory64', 'IOConnectUnmapMemory64',
                     'IOServiceClose', 'mach_absolute_time', 'pthread_mutex_trylock'):
            if '_'+name not in imports:
                raise ValueError('missing HAL binding '+name)
        evidence.update(artifact=digest(artifact), imports=sorted(imports))
        (result/'hal.json').write_text(json.dumps(evidence, indent=2)+'\n')
        result.rename(output)
        print(evidence['stage'], evidence['artifact'])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('source', type=Path, help='fixed tools/hosted/xnu-sound source directory')
    p.add_argument('output', type=Path)
    p.add_argument('--plist', type=Path, help='separately cached upstream Info.plist')
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument('--sdk', type=Path, help='compile a Mach-O object using the local 26.1 SDK')
    mode.add_argument('--xcode', action='store_true', help='link the bundle locally on macOS')
    p.add_argument('--clang', default='clang-21')
    p.add_argument('--nm', default='llvm-nm-21')
    args = p.parse_args()
    build(args.source.resolve(), args.output.resolve(), args.sdk.resolve() if args.sdk else None,
          args.plist, args.clang, args.nm)
