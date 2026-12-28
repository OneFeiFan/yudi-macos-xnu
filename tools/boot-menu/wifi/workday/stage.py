#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add suspend-aware deadlines to the optional approved WPA source projection."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'return-path/stage.py'))
ROOT, BUILD = BASE['ROOT'], BASE['BUILD']
sha, replace, checked = BASE['sha'], BASE['replace'], BASE['BASE']['checked']
PREVIOUS = '4a497859eeb30613cb4802de53a762a98d0be2dabfbe9a66d181731fafc6cd9c'
RECEIPT = 'f1f24fac7f91b5003d5f604ea09799bb0bed0645af25d99f84f4d83117aa919a'


def inputs():
    return {**BASE['inputs'](), str((HERE/'stage.py').relative_to(ROOT)): sha(HERE/'stage.py')}


def stage(output, before=False):
    folder = BASE['stage'](output)
    scan = checked(folder/'scan.c', '5d61bbe07644bb7f49677d2c386127f08adf2c8472dc4d3880f2aae20cb5cdd7')
    run = checked(folder/'scan-run.inc', '23de102b568b10124b0893d27e16073a43aa442cb03919e86f307251fa2356c5')
    permit = checked(folder/'permit.inc', 'b4775d1cd01123eae955d5f50527a92a24f97d3bdca248eac68d31ad35aca41e')
    sup = checked(folder/'supervisor.inc', 'd66836670a1028d2071bc92ffa64a1ab22751d0e82fed59ce750c1e27d23c05d')
    if before:
        return folder

    # BOOTTIME counts suspend and does not jump when users fix wall time.
    scan = replace(scan, 'CLOCK_MONOTONIC', 'CLOCK_BOOTTIME')
    scan = replace(scan, 'if (start == INT64_MAX)', 'if (start < 0 || start > INT64_MAX-18000)')
    # Stamp completion of the scan, never the potentially delayed slot write.
    changed = replace(permit, '        yw_once.seen=yw_seconds();\n', '')
    run = replace(run, permit, changed)
    run = replace(run, '    answer->count = r == 1 ? operation.count : 0;',
                  '''    answer->count = r == 1 ? operation.count : 0;
    yw_once.seen = r == 1 ? yw_seconds() : 0;''')
    run = replace(run, '    ssize_t n = write(fd, answer, sizeof(*answer));',
                  '''    // Include the drain budget and all EAGAIN/EINTR retries.
    if (answer->status == YW_READY) {
        int64_t now=now_ms();
        if (now<0 || now>=operation.until_ms || operation.until_ms-now>18000) {
            answer->status=YW_ERROR;
            answer->count=0;
        }
    }
    if (answer->status == YW_ERROR) {
        memset(answer->records, 0, sizeof answer->records);
        yw_once.seen=0;
    }
    ssize_t n = write(fd, answer, sizeof(*answer));''')

    # Active local state and a JOIN receipt accepted by the shared slot are
    # different. Only a confirmed owner is exempt from the initial deadline.
    sup = replace(sup, 'static int yw_lease_start(',
                  '''static int yw_within_join(unsigned long long now)
{
    return now && now<yw_dhcp.limit && yw_dhcp.limit-now<=28;
}

static int yw_lease_start(''')
    sup = replace(sup, 'if (yw_dhcp.active || now<yw_dhcp.limit)',
                  'if ((yw_dhcp.active && yw_owner.owned) || yw_within_join(now))')
    run = replace(run, '        ssize_t r=write(fd,&ack,sizeof ack);',
                  '''        // The host could suspend after path validation but before open.
        if (issue && ack.status==YW_READY) {
            unsigned long long now=yw_seconds();
            if (!yw_within_join(now) || now>=yw_dhcp.expires) {
                ack.status=YW_ERROR;
                yw_lease_release();
            }
        }
        ssize_t r=write(fd,&ack,sizeof ack);''')
    for name, text in [('scan.c', scan), ('scan-run.inc', run),
                       ('permit.inc', changed), ('supervisor.inc', sup)]:
        (folder/name).write_text(text)
    return folder


def build(station, previous, output):
    if ROOT/'out/rec-workday-wifi-1228' not in output.parents or output.exists():
        raise ValueError('fresh private result directory required')
    if sha(previous/'station.json') != RECEIPT or sha(previous/'wpa_supplicant') != PREVIOUS:
        raise ValueError('different preceding station')
    parent = json.loads((previous/'station.json').read_bytes())
    if parent['source'] != BASE['inputs']() or parent['elf'] != PREVIOUS:
        raise ValueError('preceding source mismatch')
    src = inputs()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        work = Path(td)
        folder = stage(work/'tree')
        overlay = {k: sha(folder/k) for k in parent['overlay']}
        if {k for k,h in overlay.items() if parent['overlay'][k] != h} != {
                'scan.c', 'scan-run.inc', 'permit.inc', 'supervisor.inc'}:
            raise ValueError('unexpected source delta')
        elf, _ = BUILD['LEASE']['compile_station'](work, station, folder)
        headers = subprocess.check_output(['aarch64-linux-gnu-readelf', '-hsW', elf], text=True)
        if any(s not in headers for s in ('AArch64', 'yw_tick', 'yw_pair', 'yw_reap_selection',
                                          'ioctl', 'flock', 'clock_gettime')) or src != inputs():
            raise ValueError('station or source changed')
        data = elf.read_bytes()
        if not all(k in data for k in (b'YWA2',b'/proc/net/route',b'wlan0:y%.8s',b'lease.record')):
            raise ValueError('missing producer checks')
        for name,origin in (('config','.config'),('ctrl','ctrl_iface.c')):
            if sha(station/'wpa/wpa_supplicant'/origin) != parent[name]:
                raise ValueError('different WPA inputs')
        dest = work/'station'
        dest.mkdir()
        binary = dest/'wpa_supplicant'
        shutil.copyfile(elf, binary)
        binary.chmod(0o755)
        report = dict(parent, schema='yudi-wifi-workday-v1', source=src, overlay=overlay,
                      previous=PREVIOUS, previous_receipt=RECEIPT, elf=sha(binary), deployed=False)
        (dest/'station.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
        dest.rename(output)
        print('WPA', report['elf'], 'receipt', sha(output/'station.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('station', 'previous', 'output'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.output.resolve() != args.output.absolute():
        parser.error('symlinked output')
    build(args.station.resolve(), args.previous.resolve(), args.output.resolve())
