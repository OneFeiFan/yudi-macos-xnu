#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Produce one isolated WPA candidate and its source and output digests."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
WIFI = HERE.parents[1]
ROOT = WIFI.parents[2]
LEASE = runpy.run_path(str(WIFI / 'lease/stage.py'))
sha = LEASE['sha']


def sources():
    return {str(p.relative_to(ROOT)): sha(p) for p in (
        HERE / 'gate.inc', HERE / 'stage.py', HERE / 'build.py',
        WIFI / 'switch/stage.py', WIFI / 'switch/switch.inc', WIFI / 'lease/stage.py',
        WIFI / 'approve/producer/stage.py', WIFI / 'approve/producer/permit.inc')}


def build(station, output):
    if ROOT / 'out' not in output.parents or output.is_symlink() or output.exists():
        raise ValueError('use a new output directory under out/')
    output.parent.mkdir(parents=True, exist_ok=True)
    src = sources()
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        tree = runpy.run_path(str(HERE / 'stage.py'))['stage'](work / 'tree')
        elf, _ = LEASE['compile_station'](work, station, tree)
        symbols = subprocess.check_output(['aarch64-linux-gnu-readelf', '-hsW', elf], text=True)
        if (not all(k in symbols for k in ('AArch64', 'yw_pair', 'yw_reap_selection', 'yw_tick'))
                or b'YWA2' not in elf.read_bytes() or src != sources()):
            raise ValueError('wrong station or changed source')
        dest = work / 'station'
        dest.mkdir()
        copy = dest / 'wpa_supplicant'
        shutil.copyfile(elf, copy)
        copy.chmod(0o755)
        if sha(copy) != sha(elf):
            raise ValueError('WPA copy mismatch')
        fields = ('scan-run.inc', 'permit.inc', 'leave-producer.inc', 'supervisor.inc',
                  'scan.c', 'scan-abi.h', 'leave-slot.h', 'yudi-approve.hpp')
        doc = dict(schema='yudi-wifi-drain-v1', deployed=False, architecture='AArch64',
                   elf=sha(copy), source=src, overlay={f: sha(tree / f) for f in fields},
                   config=sha(station / 'wpa/wpa_supplicant/.config'),
                   ctrl=sha(station / 'wpa/wpa_supplicant/ctrl_iface.c'))
        (dest / 'station.json').write_text(json.dumps(doc, indent=2, sort_keys=True) + '\n')
        dest.rename(output)
        print('WPA', doc['elf'], 'receipt', sha(output / 'station.json'))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('station', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    if args.output.is_symlink():
        cli.error('symlink output')
    build(args.station.resolve(), args.output.resolve())
