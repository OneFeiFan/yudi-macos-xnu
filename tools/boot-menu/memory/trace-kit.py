#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Derive a separate REC installer for the reviewed FKI allocation trace."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PREP = runpy.run_path(str(ROOT / 'tools/prepare-kit.py'))
WLAN = runpy.run_path(str(HERE.parent / 'rec-wlan.py'))
FILES = runpy.run_path(str(HERE.parent / 'rec-files.py'))
FIRST = runpy.run_path(str(HERE.parent / 'files/onboard/kit.py'))
sha = PREP['sha']
# Match the reproducible diagnostic, never adopt an arbitrary module by rehashing it.
RECEIPT = '942df35383327fb82038917af26baa5ed89a3c01d304009ac40a19b45ee41c47'
TAIL_RECEIPT = 'ee1ffd3e310ef75f32205ea1d24b34e3852acd4b86095da8f75ab5ea3336ad10'
EXTENTS_RECEIPT = '4c8641c9986f93716b2cafcd1805542f1e4af5dc999890d88f6ffade3030ed1f'
WRITER = 'rec-wlan/xnu.ko'
ROUTE = 'rec-wlan/route-host.json'
EXCHANGE = 'rec-files/files.json'
ONBOARD = 'rec-onboard/onboard.json'


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def check(kit):
    PREP['verify'](kit)
    WLAN['verify'](kit/'rec-wlan', kit)
    FILES['verify'](kit)
    FIRST['verify'](kit)


def project(kit, diag, dest, *, tail=False, extents=False):
    need(not (tail and extents), 'select only one projection')
    need(not dest.exists() and not dest.is_symlink(), 'destination already exists')
    need(kit not in dest.parents and diag not in dest.parents, 'nested output')
    check(kit)
    proof = diag / 'receipt.json'
    expected = EXTENTS_RECEIPT if extents else TAIL_RECEIPT if tail else RECEIPT
    need(sha(proof) == expected, 'unexpected diagnostic record')
    data = json.loads(proof.read_bytes())
    if extents:
        table = data['extents']
        need(data['parent'] == TAIL_RECEIPT and table['candidate'] == data['projected_header']
             and table['patch'] == sha(HERE/'extents/handles.patch')
             and table['generator'] == sha(HERE/'extents/project.py')
             and data['extent_builder'] == sha(HERE/'extents/build.py'), 'wrong extent inputs')
    if tail or extents:
        need(data['control'] == RECEIPT and data['tail'] == sha(HERE/'tail.h')
             and data['tail_builder'] == sha(HERE/'tail-build.py'), 'wrong fallback sources')
    blob = diag / 'xnu-diagnostic.ko'
    need(data['baseline'] == sha(kit/WRITER) and data['traced'] == sha(blob)
         and data['source_header'] == sha(ROOT/'source/xnulinux/xnu-ko/fki_extents.h')
         and data['builder'] == sha(HERE/'trace-alloc.py')
         and data['patch'] == sha(HERE/'trace-alloc.patch'), 'wrong writer or trace inputs')
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        out = Path(td)/'installer'
        shutil.copytree(kit, out, symlinks=True)
        check(out)
        shutil.copyfile(blob, out/WRITER)
        need(sha(out/WRITER) == data['traced'], 'module copy mismatch')
        inputs = json.loads((out/ONBOARD).read_text())['inputs']
        for name, record in (
                (ROUTE, lambda: WLAN['record'](out/'rec-wlan', out)),
                (EXCHANGE, lambda: FILES['record'](out, out/'rec-files')),
                (ONBOARD, lambda: FIRST['record'](out, out/'rec-onboard', inputs))):
            (out/name).write_text(json.dumps(record(), sort_keys=True, indent=2)+'\n')
        updated = set()
        rows = []
        for line in (kit/'SHA256SUMS').read_text().splitlines():
            digest, member = line.split('  ', 1)
            actual = sha(out/member)
            if actual != digest:
                updated.add(str(Path(member)))
            rows.append(actual+'  '+member+'\n')
        need(updated == {WRITER, ROUTE, EXCHANGE, ONBOARD}, 'unexpected installer delta')
        (out/'SHA256SUMS').write_text(''.join(rows))
        check(out)
        WLAN['RADIO']['publish'](out, dest)
    print('FKI trace installer', sha(dest/'SHA256SUMS'), *sorted(updated))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('installer', 'diagnostic', 'output'):
        parser.add_argument(name, type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--extents', action='store_true', help='allow the larger owner table')
    group.add_argument('--tail', action='store_true', help='select reviewed fallback instead')
    args = parser.parse_args()
    project(args.installer.resolve(strict=True), args.diagnostic.resolve(strict=True),
            args.output.absolute(), tail=args.tail, extents=args.extents)
