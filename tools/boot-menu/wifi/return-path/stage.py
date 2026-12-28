#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project bounded lease checks into one optional, independently built WPA station."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
WIFI=HERE.parent
ROOT=WIFI.parents[2]
BASE=runpy.run_path(str(WIFI/'switch/drain/stage.py'))
BUILD=runpy.run_path(str(WIFI/'switch/drain/build.py'))
sha=BUILD['sha']
replace=BASE['replace']
PREVIOUS='68a9f5491649871268ebb51bcb183e5a4943643992f2a31285eeac0b10bca180'
RECEIPT='37eb7719a133c81d41939be3247694f9404b96563d794eb128dc0b09bfb77728'


def inputs():
    return {**BUILD['sources'](),**{str(p.relative_to(ROOT)):sha(p) for p in (
        HERE/'stage.py', HERE/'path.inc', WIFI/'lease/supervisor.inc', WIFI/'lease/hook.sh',
        WIFI/'lease/lease.patch', WIFI/'guest.sh')}}


def stage(output, before=False):
    folder=BASE['stage'](output)
    source=folder/'supervisor.inc'
    text=BASE['checked'](source,'8c07dc538e0addf094300dcf0c5cbf7b9de514031aede29084f373e680ba4d5b')
    BASE['checked'](folder/'scan-run.inc','23de102b568b10124b0893d27e16073a43aa442cb03919e86f307251fa2356c5')
    BASE['checked'](folder/'lease.sh','b5f278d1ee6c9b5d6dbff0369a00d3b92e8a47d6e6f65857a0dc8ae2eace9be2')
    if before:
        return folder
    text=replace(text,'unsigned long long limit;', 'unsigned long long limit, expires, busy_until;')
    text=replace(text,'    return valid;', '''    if (valid) yw_dhcp.expires=end;
    return valid;''')
    text=replace(text,'static int yw_child_done', (HERE/'path.inc').read_text()+'\nstatic int yw_child_done')
    text=replace(text,'''        if (!yw_dhcp.active && now<yw_dhcp.limit) {
            if (!yw_lease_valid(now)) return YW_PENDING;
            if (yw_current_owner(sta)) yw_dhcp.active=1;
        }
        if (yw_dhcp.active && yw_current_owner(sta) && yw_lease_valid(now)) return YW_READY;''',
        '''        if (yw_dhcp.active || now<yw_dhcp.limit) {
            unsigned path=yr_state(now);
            if (path==YW_PENDING && (!yw_dhcp.active || yw_current_owner(sta))) return YW_PENDING;
            if (path==YW_READY && yw_current_owner(sta)) {
                yw_dhcp.active=1;
                return YW_READY;
            }
        }''')
    source.write_text(text)
    return folder


def build(station, previous, output):
    if not output.is_relative_to(ROOT/'out/rec-wifi-path-1228') or output.exists():
        raise ValueError('new private subdirectory required')
    if sha(previous/'station.json')!=RECEIPT or sha(previous/'wpa_supplicant')!=PREVIOUS:
        raise ValueError('different preceding station')
    parent=json.loads((previous/'station.json').read_bytes())
    if parent['source']!=BUILD['sources']() or parent['elf']!=PREVIOUS:
        raise ValueError('preceding source mismatch')
    src=inputs()
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        folder=stage(work/'tree')
        overlay={k:sha(folder/k) for k in parent['overlay']}
        if {k for k,h in overlay.items() if parent['overlay'][k]!=h}!={'supervisor.inc'}:
            raise ValueError('unexpected source delta')
        elf,_=BUILD['LEASE']['compile_station'](work,station,folder)
        headers=subprocess.check_output(['aarch64-linux-gnu-readelf','-hsW',elf],text=True)
        if any(s not in headers for s in ('AArch64','yw_tick','yw_pair','yw_reap_selection',
                                          'ioctl','flock')) or src!=inputs():
            raise ValueError('station or source changed')
        data=elf.read_bytes()
        if not all(k in data for k in (b'YWA2',b'/proc/net/route',b'wlan0:y%.8s',b'lease.record')):
            raise ValueError('missing producer checks')
        for name,origin in (('config','.config'),('ctrl','ctrl_iface.c')):
            if sha(station/'wpa/wpa_supplicant'/origin)!=parent[name]:
                raise ValueError('different WPA inputs')
        dest=work/'station'
        dest.mkdir()
        binary=dest/'wpa_supplicant'
        shutil.copyfile(elf,binary)
        binary.chmod(0o755)
        report=dict(parent, schema='yudi-wifi-return-path-v1', source=src, overlay=overlay,
                    previous=PREVIOUS, previous_receipt=RECEIPT, elf=sha(binary), deployed=False)
        (dest/'station.json').write_text(json.dumps(report,indent=2,sort_keys=True)+'\n')
        dest.rename(output)
        print('WPA', report['elf'], 'receipt', sha(output/'station.json'))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('station',type=Path)
    p.add_argument('previous',type=Path)
    p.add_argument('output',type=Path)
    a=p.parse_args()
    if a.output.resolve()!=a.output.absolute():
        p.error('symlinked output')
    build(a.station.resolve(),a.previous.resolve(),a.output.resolve())
