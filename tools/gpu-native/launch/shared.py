#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate the native REC shared files separately from any boot material."""
import argparse
import json
import os
from hashlib import sha256
from pathlib import Path
import re
import stat
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STOCK = 'REC-INPUT.sha256'
DISK = 'WORK-DISK'


def need(test, message):
    if not test:
        raise ValueError(message)


def desktop():
    profile = json.loads((ROOT/'manifests/native-components.json').read_bytes())
    need(profile['schema'] == 'yudi-desktop-v1' and profile['macos_build'] == '26B123'
         and len(profile['files']) == 18, 'unexpected desktop profile')
    for value in (profile['kernel'], profile['scan_abi'], *profile['files'].values()):
        need(re.fullmatch('[0-9a-f]{64}', value), 'invalid desktop digest')
    for name in profile['files']:
        path = Path(name)
        need(not path.is_absolute() and '..' not in path.parts and path.as_posix() == name
             and name not in ('', '.', STOCK, DISK), 'invalid native entry '+name)
    return profile


def catalog():
    rows = json.loads((HERE/'shared-lock.json').read_text())
    stock = json.loads((ROOT/'manifests/native-rec.json').read_text())['stock_sha256']
    need(len(rows) == 53 and DISK not in rows and STOCK not in rows, 'shared inventory')
    rows[STOCK] = dict(mode='0600', sha256=stock)
    native = desktop()['files']
    for name, entry in rows.items():
        path = Path(name)
        need(not path.is_absolute() and '..' not in path.parts and path.as_posix() == name
             and name not in native and re.fullmatch('[0-9a-f]{64}', entry['sha256'])
             and entry['mode'] in ('0600', '0700'), 'invalid shared entry '+name)
    rows[DISK] = dict(mode='0600', sha256=None)
    return rows


def disk_line(disk):
    need(re.fullmatch(r'/data/local/tmp/[A-Za-z0-9][A-Za-z0-9._-]*/work\.img', disk),
         'expected an explicit yudi work disk path')
    return (disk+'\n').encode('ascii')


def regular(root, name):
    item = root/name
    need(item.resolve() == item and item.is_relative_to(root)
         and item.is_file() and item.stat().st_nlink == 1, 'not an isolated file: '+name)
    return item


def inspect_shared(directory, disk=None):
    """Never rely on an input's own receipt or borrow missing files from a release."""
    root = directory.absolute()
    need(root.resolve() == root and root.is_dir(), 'invalid shared directory')
    locked, found = catalog(), {}
    for item in root.rglob('*'):
        need(not item.is_symlink(), 'unexpected shared symlink')
        if item.is_dir():
            continue
        name = item.relative_to(root).as_posix()
        need(name in locked, 'unexpected shared file '+name)
        path = regular(root, name)
        mode = int(locked[name]['mode'], 8)
        need(stat.S_IMODE(path.stat().st_mode) == mode, 'incorrect permissions '+name)
        data = path.read_bytes()
        if name == DISK:
            target = disk if disk is not None else data.decode('ascii').rstrip('\n')
            need(data == disk_line(target), 'wrong work disk')
        else:
            need(sha256(data).hexdigest() == locked[name]['sha256'], 'incorrect digest '+name)
        found[name] = path
    return found, sorted(locked.keys()-found.keys())


def check(directory):
    _, missing = inspect_shared(directory)
    need(not missing, 'missing shared files: '+', '.join(missing))


def collect(args):
    """Prepare a data-only tree. Missing inputs are reported, never synthesized."""
    output = args.output.absolute()
    need(output.resolve() == output and not os.path.lexists(output)
         and output.is_relative_to(ROOT/'out') and output != ROOT/'out', 'use a new path under out/')
    files, missing = inspect_shared(args.shared, args.work_disk)
    rules = catalog()
    rules[DISK]['sha256'] = sha256(disk_line(args.work_disk)).hexdigest()
    profile = desktop()
    native = profile['files']
    for name, digest in native.items():
        if name.startswith('modules/'):
            candidate = args.modules/Path(name).name
        elif name.startswith('rec-wifi/'):
            candidate = args.wifi/name
        elif name.startswith('firmware/'):
            candidate = args.firmware/Path(name).name if args.firmware else None
        else:
            candidate = args.host/name
        rules[name] = dict(sha256=digest, mode='0600' if name.startswith(('modules/', 'firmware/')) else '0700')
        if candidate is None or not os.path.lexists(candidate):
            missing.append(name)
            continue
        files[name] = regular(candidate.parent.absolute(), candidate.name)

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        result = Path(work)/'data'
        folder = result/'files'
        folder.mkdir(parents=True)
        receipt = dict(schema='rec-data-v1', bootable=False, complete=not missing,
                       missing=sorted(missing), files={})
        receipt['profile'] = profile['schema']
        for name, source in sorted(files.items()):
            dest = folder/name
            need(dest.resolve() == dest and dest.is_relative_to(folder), 'unsafe destination')
            raw = source.read_bytes()
            need(sha256(raw).hexdigest() == rules[name]['sha256'], 'changed component '+name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as stream:
                stream.write(raw)
            dest.chmod(int(rules[name]['mode'], 8))
            receipt['files'][name] = rules[name]
        (result/'receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True)+'\n')
        need(not os.path.lexists(output), 'output already exists')
        result.rename(output)
    print('REC_DATA', len(files), 'of', len(rules), 'bootable=false', 'missing', sorted(missing))
    return not missing


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('shared', 'host', 'modules', 'wifi', 'output'):
        parser.add_argument('--'+key, type=Path, required=True)
    parser.add_argument('--work-disk', required=True, help='explicit target name, never opened')
    parser.add_argument('--firmware', type=Path, help='separately built firmware directory')
    sys.exit(0 if collect(parser.parse_args()) else 2)
