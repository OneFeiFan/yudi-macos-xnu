#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline generator for a single explicitly paired REC copy transition."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import runpy
import sys
import struct
import tarfile
from uuid import UUID

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2]
sys.path.insert(0, str(HERE))
import inspect_image as scan

LOCAL = runpy.run_path(str(TOOLS/'boot-menu/rec-local.py'))
need = LOCAL['need']
sha = LOCAL['digest']
SELECT = TOOLS/'installer/select-kit.sh'
SELECT_SHA = '46aee03d7130217e0cd962a45448259a410e29b7cc555665aa11dc44bf8a5ec4'
DISK = r'/data/local/tmp/yudi-kit-[0-9a-f]{20}/work\.img'
STAT = r'''test "\$\(stat -c '%h %i %s' "\$disk"\)" = "1 ([1-9][0-9]{0,18}) ([1-9][0-9]{0,12})" \|\| fail '''


WATCH_KIT = '1d4d50f390241bb7f69cf254c9bf5eef55b8726beda5e87cff081ac30f69349b'


def checker(installer=None):
    # The original desktop and the eight-member first fetch have different
    # Finder pins. Never silently substitute one when verification fails.
    if installer is None:
        return LOCAL['check_pair']
    root = installer.absolute()
    need(root.resolve() == root and root.is_relative_to(TOOLS.parent/'out')
         and LOCAL['sha'](root/'SHA256SUMS') == WATCH_KIT, 'unexpected offline REC installer')
    runpy.run_path(str(TOOLS/'prepare-kit.py'))['verify'](root)
    return runpy.run_path(str(root/'rec/tools/boot-menu/rec-local.py'))['check_pair']


def release(folder):
    raw = LOCAL['small'](folder/'candidate.conf')
    m = re.fullmatch(rb'revision=kit-([0-9a-f]{16})\nlauncher_sha256=([0-9a-f]{64})\n', raw)
    need(m and m[1] == m[2][:16], 'revision and launcher must match')
    launcher = m[2].decode()
    name = 'kit-'+launcher[:16]+'.tar.gz'
    checks = re.findall(r'(?m)^[ \t]*verify '+re.escape(name)+r' ([0-9a-f]{64})$',
                        LOCAL['small'](folder/'recovery.sh').decode())
    need(len(set(checks)) == 1, 'missing release digest')
    data, hashes = LOCAL['metadata'](folder/name, checks[0], check_all=True)
    start, table = LOCAL['verified_table'](data, launcher)
    for key in ('sha256.installed', 'start.sh'):
        hashes.pop(key)
    need(hashes == table and data['GRAPHICS'] == b'b13\n' and data['MACOS-BUILD'] == b'26B123\n',
         'unverified REC runtime')
    path = data['WORK-DISK'].decode().removesuffix('\n')
    need(re.fullmatch(DISK, path) and data['WORK-DISK'].decode() == path+'\n', 'expected kit work.img')
    probe = data['boot-probe.sh'].decode()
    ids = re.findall(STAT, probe)
    need(len(ids) == 1 and probe.splitlines().count('disk='+path) == 1 and
         start.count('export YUDI_STATE_DIR='+path+'.yudi') == 1 and
         sum(row.startswith('export YUDI_WORK_DISK='+path+' YUDI_CONSUMER=') for row in start) == 1,
         'inconsistent disk binding')
    uuids = []
    for key in ('root_uuid','boot_uuid','preboot_uuid'):
        values = re.findall(r'\b'+key+'=([^\\s]+)', probe)
        need(len(values) == 1, 'ambiguous boot UUID')
        uuids.append(UUID(values[0]))
    inode, length = map(int, ids[0])
    need(length % scan.SECTOR == 0, 'partial sector')
    normalized = (data['start.sh'].decode().replace(path, '@PATH@')
                  .replace(sha(data['sha256.installed']), '@TABLE@'),
                  probe.replace('disk='+path+'\n', 'disk=@PATH@\n')
                  .replace(f'"1 {inode} {length}" || fail ', '"1 @IDENTITY@" || fail '),
                  {k:v for k,v in table.items() if k not in ('WORK-DISK','boot-probe.sh')})
    return dict(launcher=launcher, disk=path, inode=inode, length=length, uuids=tuple(uuids),
                normalized=normalized)


def bind_cold(binding, raw):
    anchors = {}
    with scan.source(raw) as (f, length):
        need(length == binding['length'], 'snapshot length differs from bound length')
        geometry = scan.inspect(raw, anchors)
        parts = geometry['partitions']
        need(not any(p['unclaimed_bytes'] for p in parts.values()) and
             geometry['gap_before_recovery'] == 0 and geometry['gap_after_recovery'] < scan.BLOCK,
             'incomplete GPT or APFS resize')
        h = scan.read_at(f, scan.SECTOR, scan.SECTOR)
        entries = scan.read_at(f, scan.SECTOR*2, 384)
        # Preserve disk and partition UUIDs, labels, attributes, type and order.
        stable = [h[56:72]]
        for i, name in enumerate(scan.NAMES):
            item = entries[128*i:128*(i+1)]
            stable.append(item[:32]+item[48:])
            offset = parts[name]['first']*scan.SECTOR
            stable.append(scan.read_at(f, offset+72, 16))  # APFS container UUID
        roles = list(scan.layout.volumes(f, parts['system_store']['first']*scan.SECTOR,
                                         parts['system_store']['apfs_bytes']))
        group = next(g for r, _, g in roles if r == scan.layout.SYSTEM)
        need(binding['uuids'] == (anchors['system'],group,group), 'guest boot identity changed')
        stable.append(tuple(roles))
        f.seek(0)
        digest = hashlib.sha256()
        # Only the explicit pairing operation streams the two cold copies.
        # It never opens either image for writing, clones, or mounts an image.
        # Validate the untouched startup and recovery partitions byte for
        # byte as part of that same pass. The main container alone may differ.
        segments = {key: hashlib.sha256() for key in ('isc','recovery')}
        pos = 0
        while block := f.read(1 << 20):
            digest.update(block)
            for name, h in segments.items():
                start = max(0, parts[name]['first']*scan.SECTOR-pos)
                end = min(len(block), (parts[name]['last']+1)*scan.SECTOR-pos)
                if start < end:
                    h.update(memoryview(block)[start:end])
            pos += len(block)
        need(pos == length, 'incomplete cold image')
        stable.extend(h.digest() for h in segments.values())
    return dict(binding, parts=parts, stable=stable, checksum=digest.hexdigest())


def script(before, after):
    a, b = before, after
    need(a['normalized'] == b['normalized'], 'runtime or boot arguments changed')
    need(a['stable'] == b['stable'], 'GPT or APFS identities changed')
    need(a['launcher'][:16] != b['launcher'][:16] and a['disk'] != b['disk'] and
         a['inode'] != b['inode'], 'keep independent source and candidate')
    delta = b['length']-a['length']
    x, y = a['parts'], b['parts']
    need(delta >= scan.MIB and delta % scan.MIB == 0 and x['isc'] == y['isc'] and
         x['system_store']['first'] == y['system_store']['first'] and
         y['system_store']['apfs_bytes'] == x['system_store']['apfs_bytes']+delta and
         x['recovery']['bytes'] == y['recovery']['bytes'] and
         (y['recovery']['first']-x['recovery']['first'])*scan.SECTOR == delta,
         'expected only APFS growth and recovery relocation')
    source = SELECT.read_bytes()
    need(sha(source) == SELECT_SHA, 'rebase projection against reviewed selector')
    text = source.decode()
    # This generated file accepts no arbitrary launcher or fallback values.
    gate = (HERE/'gate.sh.in').read_text()
    for key, bind in [('OLD',a),('NEW',b)]:
        for var in ('launcher','disk','inode','length','checksum'):
            gate = gate.replace('@'+key+'_'+var.upper()+'@', str(bind[var]))
    need('@' not in gate, 'unresolved selector input')
    prefix = '''test "$#" = 3
case "$1" in
    select-resized) mode=select ;;
    restore-original) mode=restore ;;
    *) exit 2 ;;
esac
sha=$2
reviewed=$3
test "$sha" = '''+b['launcher']+'''
test "$reviewed" = '''+a['launcher']+'\n'
    text = text[:text.index('reviewed=\n')]+prefix+text[text.index('case "$sha"'):]
    text = text.replace('tmp=$(mktemp -d', gate+'\ntmp=$(mktemp -d')
    text = text.replace('    for item in WORK-DISK GRAPHICS',
                        '    check_disks\n    for item in GRAPHICS')
    # A power loss after publishing the exact previous selection may leave
    # the fallback slot behind. Permit the stock idempotent cleanup branch.
    text = text.replace('        cmp -s "$active" "$tmp/new"\n',
                        '        cmp -s "$active" "$tmp/new" || cmp -s "$active" "$slot/before.conf"\n')
    need(text.count('cmp -s "$active" "$tmp/new" || cmp -s') == 1, 'missing resume guard')
    need(text.count('    check_disks\n') == 1 and text.count('check_disks()') == 1, 'missing disk guard')
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--installer', type=Path, help='pinned eight-member installer directory')
    for option in ('image','old-kit','new-kit','old-raw','new-raw','output'):
        parser.add_argument('--'+option, type=Path, required=True)
    args = parser.parse_args()
    try:
        out = args.output.absolute()
        need(out == out.resolve() and out.is_relative_to(TOOLS.parent/'out/rec-size-1228')
             and not out.exists() and not out.is_symlink(), 'new private output under out/rec-size-1228 required')
        verify = checker(args.installer)
        for folder in (args.old_kit, args.new_kit):
            verify(args.image, folder)
        a = bind_cold(release(args.old_kit), args.old_raw)
        b = bind_cold(release(args.new_kit), args.new_raw)
        data = script(a, b).encode()
        os.umask(0o077)
        with out.open('xb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        print('YUDI_RESIZE_PAIRED script_sha256='+sha(data))
    except (OSError, ValueError, KeyError, EOFError, struct.error, tarfile.TarError) as e:
        parser.error('Cannot pair these inputs: '+(e.strerror if isinstance(e,OSError) else str(e)))


if __name__ == '__main__':
    main()
