#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check strong ELF references, session isolation and rejection of stale input pairs."""
import argparse
from pathlib import Path
import re
import runpy
import subprocess as sp
import tarfile
from tempfile import TemporaryDirectory
import zipfile


def symbols(path):
    imports, exports = set(), set()
    for line in sp.check_output(['readelf', '-W', '--dyn-syms', path], text=True).splitlines():
        f = line.split()
        if len(f) < 8 or not f[0].endswith(':') or f[4] == 'LOCAL':
            continue
        symbol = f[7].replace('@@', '@')
        if f[6] == 'UND':
            if f[4] != 'WEAK':
                imports.add(symbol)
        elif f[4] in ('GLOBAL', 'WEAK', 'UNIQUE'):
            exports.add(symbol)
            if '@@' in f[7]:
                exports.add(symbol.split('@')[0])
    return imports, exports


def inspect(rt):
    files = {f.name: f for folder in ('bin', 'lib') for f in (rt/folder).iterdir()}
    needs, imports, exports = {}, {}, {}
    for name, path in files.items():
        deps = sp.check_output(['readelf', '-d', path], text=True)
        needs[name] = set(re.findall(r'NEEDED.*?\[(.*?)\]', deps))
        imports[name], exports[name] = symbols(path)
    for start in ('xm2v-hostcall', 'display-bridge', 'libxnu_m2v.so',
                  'libvulkan_freedreno.so', 'libvulkan.so.1'):
        libs = {start, 'ld-linux-aarch64.so.1'}
        while True:
            before = len(libs)
            libs.update(set.union(*(needs[n] for n in libs)))
            if len(libs) == before:
                break
        required = set.union(*(imports[n] for n in libs))
        unresolved = required-set.union(*(exports[n] for n in libs))
        print(start, 'ELFs', len(libs), 'required symbols', len(required), 'unresolved', len(unresolved))
        if unresolved or not required:
            raise ValueError(f'Invalid library closure for {start}: {sorted(unresolved)[:12]}')


def check(kit, previous, folder, qemu):
    public = folder/'kit'
    host = 'host/yudi-host-runtime-linux-arm64.tar.gz'
    with zipfile.ZipFile(kit) as z:
        for name in z.namelist():
            if name.endswith(('.partial', '.keystore', '.key', '.p12')) or any(x in name for x in
                    ('testdata', 'fixture', 'test_b13_delivery', 'session.json', 'work.img', 'candidate.conf', 'active.conf')):
                raise ValueError('Unexpected installation input: ' + name)
            if name.endswith('.sh'):
                sp.run(['sh', '-n'], input=z.read(name), check=True)
        for name in ('yudi.py', 'guest/release/MANIFEST.json', 'kernel/kernel.json', host):
            z.extract(name, public)
        print('Installer', len(z.namelist()), 'files, no fixture, placeholder disk identity or selection')
    # Use the checkout's installer, not code from an arbitrary input ZIP.
    installer = Path(__file__).resolve().parents[1]/'installer/yudi.py'
    if (public/'yudi.py').read_bytes() != installer.read_bytes():
        raise ValueError('Wrong installer revision')
    fn = runpy.run_path(str(installer))['resolve_inputs']
    fn.__globals__['KIT'] = public
    try:
        fn(previous, None, folder/'state', None)
    except ValueError as error:
        if str(error) != 'Private inputs belong to a different guest build':
            raise
        print('Old disk sidecar refused:', error)
    else:
        raise ValueError('Expected old companion to fail')
    with tarfile.open(public/host) as archive:
        if not all(m.isfile() or m.isdir() for m in archive):
            raise ValueError('Non-regular member in host bundle')
        archive.extractall(folder/'rt', filter='data')
    rt = folder/'rt'
    inspect(rt)
    if qemu:
        probe = folder/'load-probe'
        sp.run(['aarch64-linux-gnu-gcc', '-O2', '-o', probe,
                Path(__file__).with_name('load-probe.c'), '-ldl'], check=True)
        loader = [qemu.resolve(), rt/'lib/ld-linux-aarch64.so.1', '--inhibit-cache',
                  '--library-path', rt/'lib']
        for name in ('xm2v-hostcall', 'display-bridge'):
            listing = sp.check_output([*loader, '--list', rt/'bin'/name], text=True)
            if 'not found' in listing or str(rt/'lib') not in listing:
                raise ValueError('Incomplete runtime dependencies: '+name)
        sp.run([*loader, probe, 'libvulkan_freedreno.so', 'libvulkan.so.1',
                'libdisplay_producer.so', 'libxnu_m2v.so'], check=True)
        print('AArch64 user-mode RTLD_NOW OK. No hardware access.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path)
    parser.add_argument('previous', type=Path, help='A different, previously valid companion ZIP')
    parser.add_argument('--qemu', type=Path, help='Optional qemu-aarch64 for immediate binding of trusted local ARM64 libraries')
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.kit, args.previous, Path(tmp), args.qemu)
