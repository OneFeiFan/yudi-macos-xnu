#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Freeze verified components, or assemble REC using only a private cache and this tree."""
import argparse
from contextlib import contextmanager
import gzip
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
KIT = runpy.run_path(str(HERE/'kit.py'))
layout, require, sha, write = (KIT[k] for k in ('layout', 'require', 'sha', 'write'))
SCHEMA = 'yudi-rebuild-1'
REC = '68ed03c795a961a8f5bdbbf7e83526cce87516dfb1da1ec32dc29914da2c75d0'
KC = 'e062e4ff19a3aef436ee04bff37dbb18e4def50e19502c5751e51e0b999048f7'
BLOCK = 1 << 20
LOCAL = ('firmware', 'guest', 'bridge', 'pen', 'scan', 'image')


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True, allow_nan=False)+'\n').encode()


def listing():
    files, groups, _ = layout()
    items = {'components/'+k for k, row in files.items() if row[0] == 'component'}
    items.update(f'{group}/{k}' for group, paths in groups.items() for k in paths)
    # Keep similar large KCs adjacent in the zstd long-distance window.
    return sorted(items, key=lambda n: (not n.endswith('/kc.bin'), n))


def copy_blob(source, dest, size):
    h = hashlib.sha256()
    while size:
        data = source.read(min(size, BLOCK))
        require(data, 'short component')
        h.update(data)
        dest.write(data)
        size -= len(data)
    return h.hexdigest()


@contextmanager
def fresh(out):
    require(out.parent.resolve(strict=True) == out.parent and not os.path.lexists(out),
            'use a fresh destination under an existing directory')
    with TemporaryDirectory(dir=out.parent) as folder:
        dest = Path(folder)/'result'
        dest.mkdir(mode=0o700)
        yield dest
        require(not os.path.lexists(out), 'output already exists')
        dest.rename(out)


def inspect_clock(path, expected):
    # Optional transport receipt. Only times and a digest are carried into the cache.
    # No archived payload or script is extracted.
    require(sha(path) == expected, 'unmatched reference')
    with path.open('rb') as f:
        stamp = struct.unpack('<I', f.read(8)[4:8])[0]
    times = {}
    with tarfile.open(path, 'r|gz') as tar:
        for m in tar:
            require(m.name not in times and len(times) < 256 and (m.isfile() or m.isdir())
                    and set(m.pax_headers) <= {'mtime'}, 'unrecognized tar entry')
            times[m.name] = m.mtime
    return dict(archive=expected, gzip=stamp, members=times)


def collect(args):
    specs, groups, sums = layout()
    installer = args.installer
    require(KIT['regular'](installer/'SHA256SUMS').read_bytes() == sums, 'installer receipt')
    roots = {g: args.local/g for g in LOCAL}
    roots.update({g: getattr(args, g) for g in groups if g not in LOCAL or g == 'image'})
    roots['components'] = installer
    require(sha(roots['image']/'recovery.img') == REC and sha(roots['desktop']/'kc.bin') == KC,
            'unpaired image or desktop')
    # Resolve disk identity locally with the audited source, never by executing input code.
    api = runpy.run_path(str(HERE.parent/'rec-local.py'))
    ids = api['previous'](args.state, installer, roots['firmware'])
    clock = inspect_clock(Path(args.reference[0]).absolute(), args.reference[1]) if args.reference else None
    meta = dict(schema=SCHEMA, kit=KIT['PIN'], binding=ids, clock=clock, files={})
    with fresh(args.output) as dest:
        blob = dest/'components.zst'
        with blob.open('xb') as out, subprocess.Popen(
                ['zstd', '-q', '-3', '--long=27', '-T1', '-c'], stdin=subprocess.PIPE, stdout=out) as z:
            with z.stdin:
                for name in listing():
                    group, rel = name.split('/', 1)
                    p = KIT['regular'](roots[group]/rel)
                    st = p.stat()
                    require(0 < st.st_size <= 2**28, name)
                    with p.open('rb') as f:
                        digest = copy_blob(f, z.stdin, st.st_size)
                        require(not f.read(1), 'component grew')
                    if group == 'components':
                        require(specs[rel][2:] == [st.st_size, digest], 'wrong component: '+name)
                    meta['files'][name] = [st.st_mode & 0o777, st.st_size, digest]
            require(z.wait() == 0, 'compression failed')
        meta['blob'] = sha(blob)
        write(dest/'index.json', encode(meta))
        print('private index SHA-256', sha(dest/'index.json'))
        print('files', len(meta['files']), 'raw bytes', sum(x[1] for x in meta['files'].values()),
              'compressed bytes', blob.stat().st_size)


def unpack(cache, receipt, dest):
    index = cache/'index.json'
    require(sha(index) == receipt, 'different private index')
    meta = json.loads(index.read_bytes())
    blob = cache/'components.zst'
    require(meta['schema'] == SCHEMA and meta['kit'] == KIT['PIN'] and
            set(meta['files']) == set(listing()) and sha(blob) == meta['blob'], 'component cache')
    with blob.open('rb') as raw, subprocess.Popen(
            ['zstd', '-qdc', '--long=27'], stdin=raw, stdout=subprocess.PIPE) as z:
        with z.stdout:
            for name in listing():  # Only trusted layout paths, never names from the archive.
                mode, size, digest = meta['files'][name]
                require(type(size) is int and 0 < size <= 2**28 and
                        type(mode) is int and 0 <= mode <= 0o777, 'bad component fields')
                p = dest/name
                p.parent.mkdir(parents=True, exist_ok=True)
                with p.open('xb') as f:
                    require(copy_blob(z.stdout, f, size) == digest, 'changed component: '+name)
                p.chmod(mode)
            require(not z.stdout.read(1), 'unexpected trailing bytes')
        require(z.wait() == 0, 'decompression failed')
    require(sha(dest/'image/recovery.img') == REC and sha(dest/'desktop/kc.bin') == KC,
            'unexpected recovery or desktop')
    return meta


def repack(source, target, clock):
    # The stock installer records current gzip and PAX times. Restore only these fields.
    # Require bit equality with an explicitly supplied reference, or use epoch zero.
    seen = set()
    with tarfile.open(source, 'r|gz') as src, target.open('xb') as stream, \
            gzip.GzipFile(filename=target.name, fileobj=stream, mode='wb',
                          mtime=clock['gzip'] if clock else 0) as gz, \
            tarfile.open(fileobj=gz, mode='w') as dst:
        for m in src:
            require(m.name not in seen and (m.isdir() or m.isfile())
                    and set(m.pax_headers) <= {'mtime'}, 'bad prepared member')
            seen.add(m.name)
            m.pax_headers = {}
            m.mtime = clock['members'][m.name] if clock else 0
            dst.addfile(m, src.extractfile(m) if m.isfile() else None)
    if clock:
        require(seen == set(clock['members']) and sha(target) == clock['archive'],
                'transport differs after clock normalization')


def build(args):
    with fresh(args.output) as result:
        temp = result.parent
        kit, inputs, prepared = (temp/n for n in ('kit', 'inputs', 'prepared'))
        meta = unpack(args.cache, args.sha256, inputs)
        KIT['materialize'](kit, inputs/'components')
        api = runpy.run_path(str(kit/'rec/tools/boot-menu/rec-local.py'))
        require(set(api['names']()) == set(LOCAL), 'unexpected private groups')
        table = api['inventory']({k: inputs/k for k in LOCAL})
        write(inputs/'local.json', encode(dict(format='yudi-rec-1', kit=KIT['PIN'],
              binding=meta['binding'], files=table)))
        write(inputs/'local.sha256', (sha(inputs/'local.json')+'  local.json\n').encode())
        subprocess.run([sys.executable, '-IB', kit/'prepare.py', '--rec-tune', '--rec-all-cpus',
                        '--rec-cache', kit/'rec-memory', '--rec-local', inputs,
                        '--output', prepared, '--rec-wlan', inputs/'station', '--rec-files',
                        '--rec-power', inputs/'power', '--rec-switch', inputs/'projection',
                        '--rec-desktop-wifi', inputs/'desktop', inputs/'client'], check=True)
        output = result/'prepared'
        output.mkdir()
        archive, = prepared.glob('kit-*.tar.gz')
        repack(archive, output/archive.name, meta['clock'])
        shutil.copyfile(prepared/'candidate.conf', output/'candidate.conf')
        launcher = (output/'candidate.conf').read_text().split('launcher_sha256=')[1].strip()
        runpy.run_path(str(kit/'prepare.py'))['recovery_commands'](output, launcher)
        info = api['check_pair'](inputs/'image', output)
        require(info['recovery'] == REC and info['desktop'] == 'desktop-init-v1'
                and info['archive'] == archive.name and info['files'] == 80, 'invalid pair')
        (inputs/'image').rename(result/'image')
        report = dict(launcher=launcher, archive=sha(output/archive.name), kc=KC, recovery=REC,
                      installer=KIT['PIN'], matched=info, deployed=False)
        write(result/'build.json', encode(report))
        print('checked', launcher, report['archive'], info['files'])


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    cmd = p.add_subparsers(dest='action', required=True)
    c = cmd.add_parser('collect')
    for option in ('installer', 'local', 'state', 'image', 'station', 'desktop', 'client',
                   'power', 'projection', 'output'):
        c.add_argument('--'+option, type=lambda s: Path(s).absolute(), required=True)
    c.add_argument('--reference', nargs=2, metavar=('ARCHIVE', 'SHA256'))
    b = cmd.add_parser('build')
    for option in ('cache', 'output'):
        b.add_argument('--'+option, type=lambda s: Path(s).absolute(), required=True)
    b.add_argument('--sha256', required=True)
    args = p.parse_args()
    (collect if args.action == 'collect' else build)(args)


if __name__ == '__main__':
    main()
