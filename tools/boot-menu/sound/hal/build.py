#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build macOS's sound device on Linux, signed ad hoc, with its installer.

  python3 tools/boot-menu/sound/hal/build.py SDK PREFIX out/sound-hal

SDK: MacOSX26.1.sdk. PREFIX: the folder of the ld64 956.6 that metal-local.sh
uses, with bin/arm64-apple-darwin20.0.0-ld. Needs clang-21, llvm-21 and rcodesign. OUTPUT gets XnuAudio.tgz and
install-sound.sh, which knows the digest of it. No device access.
"""
import argparse
from gzip import GzipFile
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
NAME, EXPORT = 'XnuAudio', '_XnuAudio_Create'
LINKER = 'a0752a108b884d599874e9e5781739f56cc60896af069bad0fe17bffba7b9e17'  # as in metal-local.sh
FRAMEWORKS = ('CoreAudio', 'CoreFoundation', 'IOKit')
FLAGS = ('-std=gnu17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-fptrauth-calls', '-fptrauth-returns',
         '-fptrauth-intrinsics', '-fptrauth-vtable-pointer-address-discrimination', '-fptrauth-vtable-pointer-type-discrimination')


def need(ok, why):
    if not ok:
        raise ValueError(why)


def out(*command):
    return sp.run([str(c) for c in command], check=True, stdout=sp.PIPE, text=True).stdout


def compile_(sdk, prefix, work):
    bundle = work/f'{NAME}.driver'
    binary = bundle/'Contents/MacOS'/NAME
    binary.parent.mkdir(parents=True)
    shutil.copyfile(HERE/'Info.plist', bundle/'Contents/Info.plist')
    sp.run(['clang-21', '-target', 'arm64e-apple-macos26.0', '-isysroot', sdk, *FLAGS, '-c', HERE/'XnuAudio.c', '-o', work/'XnuAudio.o'], check=True)
    linker = prefix/'bin/arm64-apple-darwin20.0.0-ld'
    need(sha256(linker.read_bytes()).hexdigest() == LINKER, 'need ld64 956.6')
    sp.run([linker, '-arch', 'arm64e', '-bundle', '-platform_version', 'macos', '26.0', '26.1', '-syslibroot', sdk,
            '-exported_symbol', EXPORT, *(a for f in FRAMEWORKS for a in ('-framework', f)), '-lSystem', '-o', binary, work/'XnuAudio.o'], check=True)
    sp.run(['rcodesign', 'sign', bundle], check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    return bundle, binary


def check(binary):
    """One architecture, one entry point, and only the system's libraries."""
    header = out('llvm-otool-21', '-hv', binary)
    need(re.search(r'ARM64\s+E\b.*BUNDLE', header), 'not an arm64e bundle')
    exported = [x.split()[-1] for x in out('llvm-nm-21', '-gU', binary).splitlines() if x.strip()]
    need(exported == [EXPORT], f'unexpected exports {exported}')
    libraries = [x.split(' (')[0].strip() for x in out('llvm-otool-21', '-L', binary).splitlines()[1:] if x.strip()]
    libraries = [x for x in libraries if x.startswith('/')]
    need(len(libraries) == 4 and all(x.startswith(('/System/Library/Frameworks/', '/usr/lib/libSystem')) for x in libraries), f'unexpected libraries {libraries}')


def pack(bundle, path):
    """The same bytes for the same files."""
    with path.open('xb') as raw, GzipFile(filename='', fileobj=raw, mode='wb', mtime=0) as gz, tarfile.open(mode='w', fileobj=gz, format=tarfile.USTAR_FORMAT) as tar:
        for p in sorted(bundle.rglob('*')):
            if p.is_file():
                m = tarfile.TarInfo(str(p.relative_to(bundle.parent)))
                m.size, m.mode = p.stat().st_size, 0o755 if p.parent.name == 'MacOS' else 0o644
                tar.addfile(m, BytesIO(p.read_bytes()))


def build(sdk, prefix, output):
    need(not os.path.lexists(output), 'choose a new output')
    need(json.loads((sdk/'SDKSettings.json').read_bytes())['Version'] == '26.1', 'need MacOSX26.1.sdk')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as d:
        work, result = Path(d)/'work', Path(d)/'result'
        work.mkdir()
        result.mkdir()
        bundle, binary = compile_(sdk, prefix, work)
        check(binary)
        pack(bundle, result/'XnuAudio.tgz')
        digest = sha256((result/'XnuAudio.tgz').read_bytes()).hexdigest()
        script = (HERE/'install-sound.sh.in').read_text()
        need(script.count('@SHA256@') == 1, 'installer template')
        (result/'install-sound.sh').write_text(script.replace('@SHA256@', digest))
        sp.run(['sh', '-n', result/'install-sound.sh'], check=True)
        result.rename(output)
    print('XNU_AUDIO', digest)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('sdk', type=Path)
    cli.add_argument('prefix', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    build(args.sdk.resolve(), args.prefix, args.output.absolute())
