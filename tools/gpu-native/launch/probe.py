#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Render the native REC probe from validated host, guest and disk inputs."""
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DEVICE = ROOT/'tools/device-launch'
MEM = runpy.run_path(str(ROOT/'tools/boot-menu/rec-memory.py'))
LAYOUT = runpy.run_path(str(ROOT/'tools/disk_layout.py'))
SHARED = runpy.run_path(str(HERE/'shared.py'))
BUILD_ID = 'd8e7b436b46c6ff9431ad659a8381da7a6d2c6a7'
NOTES = bytes.fromhex('0600000001000000000100004c696e757800000000000000'
                      '040000001400000003000000474e5500'+BUILD_ID)


def change(text, key, value):
    if text.count(key) != 1:
        raise ValueError('expected one probe field '+key)
    return text.replace(key, value)


def copy_shared(directory, kit, disk):
    line = SHARED['disk_line'](disk)
    files, missing = SHARED['inspect_shared'](directory)
    if missing:
        raise ValueError('missing REC inputs: '+', '.join(missing))
    rules = SHARED['catalog']()
    for name, src in sorted(files.items()):
        rule = rules[name]
        data = line if name == 'WORK-DISK' else src.read_bytes()
        if name != 'WORK-DISK' and sha256(data).hexdigest() != rule['sha256']:
            raise ValueError('changed shared input '+name)
        dst = kit/name
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open('xb') as f:
            f.write(data)
        dst.chmod(int(rule['mode'], 8))


def render(kit, pins, image, disk, inode):
    if type(inode) is not int or inode < 1 or (kit/'WORK-DISK').read_bytes() != SHARED['disk_line'](disk):
        raise ValueError('work disk identity mismatch')
    ids = LAYOUT['read_layout'](image)
    rec = json.loads((ROOT/'manifests/native-rec.json').read_bytes())
    module = pins['modules/xnu.ko']
    fields = dict(WORK_DISK=disk, DISK_ID=f"{inode} {ids['disk_bytes']}",
                  KC_SHA=pins['firmware/kc.bin'], CACHE_SHA=pins['firmware/trustcache.bin'],
                  ROOT_UUID=ids['root_uuid'], BOOT_UUID=ids['boot_uuid'], PREBOOT_UUID=ids['preboot_uuid'])
    fit = (HERE/'fit-guard.sh.in').read_text()
    for key, value in dict(FIT_NOTES=sha256(NOTES).hexdigest(), FIT_BOOT=rec['boot_sha256'],
                           FIT_ID=BUILD_ID, FIT_TAG=rec['boot_sha256'][:16], FIT_MOD=module[:16],
                           MODULE_SHA=module).items():
        fit = change(fit, '@'+key+'@', value)
    with (kit/'firmware/kc.bin').open('rb') as f:
        boot = MEM['boot_bytes'](*MEM['kc_span'](f), (kit/'firmware/trustcache.bin').stat().st_size)
    if not 0 < boot <= 256 * MEM['M']:
        raise ValueError('REC bootstrap outside supported range')
    guard = (HERE/'rec-budget.sh.in').read_text()
    guard = change(guard, '@BOOT_BYTES@', str(boot))
    guard = change(guard, '@BOOT_MIB@', str(boot // (MEM['UNIT'] * MEM['M']) * MEM['UNIT']))
    plan = ((DEVICE/'fki-budget.sh').read_text() +
            'yudi_fki_budget "$1" /proc /sys/module/fki/parameters || fail "FKI memory preflight"\n'
            + guard + 'set -- "ram_mb=$ram" "ram_min_mb=$ram_min" "host_guard_mb=$host_guard"\n'
            'if [ -z "$single" ]; then set -- "$@" fki_loan=1; fi')
    probe = (DEVICE/'boot-probe.sh').read_text()
    probe = change(probe, 'phase=memory\n', fit+'phase=memory\n')
    probe = change(probe, ' rec_wifi=1\n', ' rec_wifi=1 rec_wifi_native=1\n')
    probe = change(probe, 'original trustcache checksum', 'native trustcache checksum')
    probe = MEM['all_cpu_probe'](kit, probe)
    for stage, anchor in [('budget', 'phase=memory'), ('prepared', 'phase=insmod')]:
        probe = change(probe, anchor+'\n', anchor+'\n'+
                       'if [ -z "$single" ] && [ "$check_host$check_memory" = 00 ]; then\n'
                       f'    "$here/bin/yudi-rec-mem" {stage} "$here" || :\nfi\n')
    for key, value in dict(fields, MODULE_SHA=module, MEMORY_PLAN=plan).items():
        probe = change(probe, '@'+key+'@', value)
    if re.search(r'@[A-Z_]+@', probe):
        raise ValueError('unbound boot probe field')
    return probe
