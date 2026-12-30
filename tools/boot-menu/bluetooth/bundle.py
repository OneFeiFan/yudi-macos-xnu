#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble /data/adb/yudi-bt: yudi-bt, its script and BlueZ for ARM64.

BlueZ and D-Bus are unmodified Ubuntu 24.04 packages, pinned in
ubuntu-arm64.sha256. --refresh resolves a new list from the archive's index.
Firmware is not included, the script reads it from the tablet.
"""
import argparse
from hashlib import sha256
import lzma
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
LOCK = HERE/'ubuntu-arm64.sha256'
ARCHIVE = 'https://ports.ubuntu.com/ubuntu-ports/'
PROGRAMS = {'usr/libexec/bluetooth/bluetoothd': 'bluez', 'usr/bin/bluetoothctl': 'bluez', 'usr/bin/dbus-daemon': 'dbus-daemon'}
LIB = 'usr/lib/aarch64-linux-gnu'


def fetch(path):
    with urllib.request.urlopen(ARCHIVE+path, timeout=120) as r:
        return r.read()


def needed(elf):
    out = sp.check_output(['readelf', '-d', elf], text=True, stderr=sp.DEVNULL)
    return re.findall(r'\(NEEDED\).*\[(.+?)\]', out)


def unpack(names, cache, root):
    """names: iterable of (sha256, archive path)."""
    for want, path in names:
        f = cache/Path(path).name
        if not f.exists():
            f.write_bytes(fetch(path))
        if sha256(f.read_bytes()).hexdigest() != want:
            raise ValueError('package digest '+path)
        sp.run(['dpkg-deb', '-x', f, root], check=True)


def closure(root):
    """Programs plus every library they load, by file name."""
    found, queue = {}, [root/p for p in PROGRAMS]
    while queue:
        f = queue.pop()
        if f.name in found:
            continue
        real = f.resolve()
        if not real.is_relative_to(root.resolve()):
            real = root/str(f.readlink()).lstrip('/')
        found[f.name] = real
        for n in needed(real):
            options = [root/LIB/n, root/LIB/'elfutils'/n, root/'lib/aarch64-linux-gnu'/n]
            hit = next((o for o in options if o.exists()), None)
            if hit is None:
                raise FileNotFoundError(n)
            queue.append(hit)
    return found


def refresh(cache):
    index = {}
    for suite in ('noble', 'noble-updates', 'noble-security'):
        text = lzma.decompress(fetch(f'dists/{suite}/main/binary-arm64/Packages.xz')).decode()
        for block in text.split('\n\n'):
            f = dict(re.findall(r'^(\S+): (.*)$', block, re.M))
            if 'Package' in f:
                old = index.get(f['Package'])
                if old is None or sp.run(['dpkg', '--compare-versions', f['Version'], 'gt', old['Version']]).returncode == 0:
                    index[f['Package']] = f
    chosen = {}
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        todo = sorted(set(PROGRAMS.values()) | {'libc6'})
        while todo:
            name = todo.pop()
            if name in chosen or name not in index:
                continue
            f = index[name]
            chosen[name] = (f['SHA256'], f['Filename'])
            unpack([chosen[name]], cache, root)
            deps = re.split(r'[,|]', f.get('Depends', '')+','+f.get('Pre-Depends', ''))
            todo += [n for n in (re.sub(r'[ (:].*', '', x.strip()) for x in deps) if n.startswith(('lib', 'zlib')) and n not in chosen]
        used = {p.resolve() for p in closure(root).values()}
        keep = []
        for name, (digest, path) in sorted(chosen.items()):
            files = sp.check_output(f'dpkg-deb --fsys-tarfile {cache/Path(path).name} | tar -t', shell=True, text=True).split('\n')
            if any((root/x.lstrip('./')).resolve() in used for x in files if x and not x.endswith('/')):
                keep.append(f'{digest}  {path}\n')
    LOCK.write_text(''.join(keep))


def build(output, cache):
    output.mkdir(mode=0o700)
    run = output/'run'
    run.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        unpack((l.split() for l in LOCK.read_text().splitlines()), cache, root)
        for name, f in closure(root).items():
            shutil.copyfile(f, run/name)
            (run/name).chmod(0o700)
            sp.run(['aarch64-linux-gnu-strip', '--strip-unneeded', run/name], check=True)
            if 'AArch64' not in sp.check_output(['readelf', '-h', run/name], text=True):
                raise ValueError('wrong architecture '+name)
        notices = output/'licenses'
        notices.mkdir()
        for c in sorted((root/'usr/share/doc').glob('*/copyright')):
            if c.exists():
                shutil.copyfile(c, notices/c.parent.name)
    sp.run(['go', 'build', '-trimpath', '-buildvcs=false', '-ldflags=-s -w -buildid=', '-o', output/'yudi-bt', '.'], cwd=HERE,
           env=dict(os.environ, CGO_ENABLED='0', GOOS='linux', GOARCH='arm64'), check=True)
    shutil.copyfile(HERE/'yudi-bt.sh', output/'yudi-bt.sh')
    for n in ('yudi-bt', 'yudi-bt.sh'):
        (output/n).chmod(0o700)
    files = sorted(p for p in output.rglob('*') if p.is_file())
    (output/'SHA256SUMS').write_text(''.join(f'{sha256(p.read_bytes()).hexdigest()}  {p.relative_to(output)}\n' for p in files))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--refresh', action='store_true')
    cli.add_argument('--cache', type=Path, default=Path(tempfile.gettempdir())/'yudi-bt-debs')
    cli.add_argument('output', type=Path, nargs='?', help='new directory')
    args = cli.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    if args.refresh:
        refresh(args.cache)
    if args.output:
        build(args.output.absolute(), args.cache)
