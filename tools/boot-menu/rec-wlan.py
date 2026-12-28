#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build and bind the optional independent Wi-Fi path. The diagnostic kit stays intact."""
import argparse
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WIFI = HERE/'wifi'
RADIO = runpy.run_path(str(HERE/'rec-radio.py'))
sha, require, exact = (RADIO[n] for n in ('digest','require','exact'))
HOOKS = ('auto.sh','link.sh','lease.sh')
FILES = {'xnu.ko':'modules/xnu.ko', 'wpa_supplicant':'rec-wifi/wpa_supplicant',
         'xnu-net':'rec-wifi/xnu-net', **{n:'rec-wifi/'+n for n in HOOKS}}
MODE = 'route-v2'
GUEST = 'wifi15'
OFFER = 'yudi-wifi-offers'
APPROVE = WIFI/'approve'


def inputs():
    return {n:sha(WIFI/n) for n in ('scan-abi.h','leave-slot.h','leave.patch','leave-radio.inc',
                                     'leave-producer.inc','leave-stage.py','leave-pair.py','after-disk.patch',
                                     'xnu-net-route.patch','route-guest.lock.json')}


def module_record(path, host):
    return dict(mode=MODE, parent=sha(host/'host.json'), inputs=inputs(), module=sha(path/'xnu.ko'))


def projector(tmp):
    # Apply the boot ordering change only to the host module, after the leave overlay.
    folder = runpy.run_path(str(WIFI/'leave-stage.py'))['stage'](tmp/'overlay')
    code = runpy.run_path(str(WIFI/'leave-pair.py'))
    work = tmp/'work'
    require(code['prepare'](work,tmp/'overlay') == folder,'wrong projection')
    return code,work,folder


def build_module(build, kernel, modules, host, dest):
    RADIO['check_host'](host,modules)
    require(sha(build/'xnu.ko') == sha(host/'xnu.ko'), 'wrong module build')
    with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
        tmp = Path(d)
        RADIO['export_host'](build,modules,tmp/'rechecked')
        require(sha(tmp/'rechecked/host.json') == sha(host/'host.json'), 'changed driver')
        code,work,folder = projector(tmp)
        result = code['module_build'](work,folder,build,kernel)
        out = tmp/'module'
        out.mkdir()
        shutil.copyfile(result,out/'xnu.ko')
        require(sha(out/'xnu.ko') != sha(host/'xnu.ko'), 'diagnostic module')
        RADIO['save'](out,'module.json',module_record(out,host))
        RADIO['publish'](out,dest)


def station_build(station, out, tmp, run):
    for name in RADIO['RUN']:
        require(sha(station/'run'/name) == sha(run/name),'unpaired station '+name)
    for name in RADIO['NET']:
        require(sha(station/'network'/name) == sha(run/name),'wrong network library '+name)
    managed = runpy.run_path(str(WIFI/'lease/stage.py'))
    folder = managed['stage'](tmp/'overlay')
    work = tmp/'work'
    work.mkdir()
    runpy.run_path(str(APPROVE/'producer/stage.py'))['apply'](folder)
    subprocess.run(['patch','-s','--batch','--forward','--fuzz=0','-p1',
                    '-i',APPROVE/'start.patch'],cwd=folder,check=True)
    subprocess.run(['sh','-n',folder/'auto.sh'],check=True)
    subprocess.run(['bash',APPROVE/'scan/build.sh',out/OFFER],check=True)
    producer,env = managed['compile_station'](work,station,folder)
    for name in HOOKS:
        shutil.copyfile(folder/name,out/name)
    shutil.copyfile(HERE.parent/'installer/network/xnu_net.c',work/'xnu_net.c')
    subprocess.run(['patch','-s','--batch','--forward','--fuzz=0','-p1',
                    '-i',WIFI/'xnu-net-route.patch'],cwd=work,check=True)
    subprocess.run(['aarch64-linux-gnu-gcc',*env['CFLAGS'].split(),'-DYUDI_REC_RESOLVER',
                    '-DYUDI_WIFI_ROUTE=1','-Wall','-Werror','-Wno-unused-parameter',
                    work/'xnu_net.c','-o',work/'xnu-net',*env['LDFLAGS'].split(),
                    station/'network/libslirp.so.0'],check=True)
    for f in (producer,work/'xnu-net'):
        dst = out/f.name
        subprocess.run(['aarch64-linux-gnu-strip','--strip-unneeded',f,'-o',dst],check=True)
        elf = subprocess.check_output(['aarch64-linux-gnu-readelf','-hd',dst],text=True)
        libs = re.findall(r'NEEDED.*\[(.*?)\]',elf)
        require('AArch64' in elf and libs and set(libs) <= set(RADIO['RUN']), 'unpaired ELF '+f.name)
        require(sha(dst) != sha(run/f.name), 'diagnostic executable '+f.name)


def record(path, kit):
    radio = kit/'rec-radio'
    lease = {n:sha(WIFI/'lease'/n) for n in ('stage.py','hook.sh','lease.patch','base.json','supervisor.inc')}
    approval = {n:sha(APPROVE/n) for n in ('producer/permit.inc','producer/permit.patch',
                 'producer/stage.py','scan/build.sh','scan/offers.c','start.patch','yudi-approve.hpp')}
    return dict(schema=2,mode=MODE,radio=sha(radio/'radio.json'),lease=lease,approval=approval,
                scanner=sha(path/OFFER),
                module=module_record(path,radio/'modules'),
                files={f:sha(path/f) for f in FILES})


def verify(path, kit):
    exact(path, {*FILES,OFFER,'route-host.json'})
    data = record(path,kit)
    require(json.loads((path/'route-host.json').read_text()) == data, 'mixed Wi-Fi components')
    for f,where in FILES.items():
        ref = kit/'rec-radio'/('modules' if f=='xnu.ko' else 'station/run')/f
        raw = (path/f).read_bytes()
        require(data['files'][f] != sha(ref) and
                raw.startswith(b'#!/system/bin/sh\n' if f in HOOKS else b'\x7fELF'),
                'invalid route member '+where)
    require(data['files']['lease.sh']==data['lease']['hook.sh'] and
            b'sh lease.sh recover' in (path/'auto.sh').read_bytes() and
            b'exec ./busybox udhcpc -f' in (path/'link.sh').read_bytes() and
            b'/tmp/yudi-wifi/lease.ready\0' in (path/'wpa_supplicant').read_bytes(),
            'managed station incomplete')
    require((path/OFFER).read_bytes().startswith(b'\x7fELF') and
            b'/tmp/yudi-wifi/ctrl/wlan0' in (path/OFFER).read_bytes() and
            b'/system/bin/yudi-wifi-offers' in (path/'auto.sh').read_bytes() and
            b'allow-once' in (path/'wpa_supplicant').read_bytes(), 'wireless approval incomplete')
    return data


def build_pair(module, station, kit, dest):
    RADIO['verify'](kit/'rec-radio',kit)
    exact(module,('xnu.ko','module.json'))
    proof = json.loads((module/'module.json').read_text())
    require(proof == module_record(module,kit/'rec-radio/modules'), 'wrong Wi-Fi module')
    (ROOT/'out').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'out') as d, tempfile.TemporaryDirectory(dir=dest.parent) as b:
        out = Path(b)/'route'
        out.mkdir()
        shutil.copyfile(module/'xnu.ko',out/'xnu.ko')
        station_build(station,out,Path(d),kit/'rec-radio/station/run')
        require(module_record(out,kit/'rec-radio/modules') == proof,'changed module')
        RADIO['save'](out,'route-host.json',record(out,kit))
        verify(out,kit)
        RADIO['publish'](out,dest)


def check_binding(receipt, hashes):
    versions = json.loads((WIFI/'route-guest.lock.json').read_text())
    lock = versions[GUEST]
    bound_kc = runpy.run_path(str(HERE/'power-wake/pair.py'))['binding'](receipt,hashes)
    if 'wifi' not in receipt:
        require(receipt['kc_sha256'] not in (versions['kc_sha256'],lock['kc_sha256']),
                'route KC missing host binding')
        return 'diagnostic'
    require(all(n in hashes for n in FILES.values()) and
            bound_kc == lock['kc_sha256'] and
            receipt['wifi'] == dict(mode=MODE, guest=lock['receipt_sha256'],
                                    files={f:hashes[name] for f,name in FILES.items()}) and
            'scan_kc' not in receipt and 'unchanged_from_scan' not in receipt,
            'wrong route KC or host binding')
    return MODE


def stage(kit, runtime, guest, pen, host, diagnostic):
    # The caller has verified the diagnostic pair. Only modify its staging copy.
    local = json.loads((runtime/'REC-INPUT.json').read_text())
    guest_api = runpy.run_path(str(WIFI/'route-guest.py'))
    route = guest_api['verify'](kit/'kernel',guest,pen,variant=GUEST)
    require(local['kc_sha256'] == diagnostic == sha(runtime/'firmware/kc.bin') and
            route['abi'] == sha(WIFI/'scan-abi.h') == (runtime/'WIFI-ONCE').read_text().strip()
            and all(local[k] == v for k,v in route['pair'].items()), 'mixed input identity')
    for key in ('leave-slot.h','leave.patch','scan-abi.h','scan-host.h','scan-run.inc'):
        require(route['inputs']['tools/boot-menu/wifi/'+key] == sha(WIFI/key),'guest protocol '+key)
    require(host == verify(kit/'rec-wlan',kit), 'route package changed')
    for row in (runtime/'REC-INPUT.sha256').read_text().splitlines():
        if row.endswith('  /system/bin/'+OFFER):
            require(row == host['scanner']+'  /system/bin/'+OFFER,'different recovery scanner')
    for name,dst in FILES.items():
        shutil.copyfile(kit/'rec-wlan'/name,runtime/dst)
    shutil.copyfile(guest/'kc.bin',runtime/'firmware/kc.bin')
    hashes = {dst:sha(runtime/dst) for dst in FILES.values()}
    require(sha(runtime/'firmware/kc.bin') == route['kc'],'changed route KC')
    local['diagnostic'] = dict(kc=diagnostic,scan_kc=local.pop('scan_kc'),
                               unchanged_from_scan=local.pop('unchanged_from_scan'))
    local['kc_sha256'] = route['kc']
    local['wifi'] = dict(mode=MODE,guest=sha(guest/'route.json'),files=host['files'])
    check_binding(local,hashes)
    RADIO['save'](runtime,'REC-INPUT.json',local)
    print('REC experimental WLAN paired, KC',route['kc'][:12])
    return route['kc']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True)
    for action,func,paths in [('module',build_module,'build kernel modules host dest'),
                              ('pair',build_pair,'module station kit dest')]:
        cmd = sub.add_parser(action)
        cmd.set_defaults(func=func)
        for name in paths.split():
            cmd.add_argument(name,type=Path)
    args = vars(parser.parse_args())
    fn = args.pop('func')
    try:
        fn(**{k:p.absolute() for k,p in args.items()})
        print('REC WLAN verified',fn.__name__)
    except (ValueError,OSError,subprocess.CalledProcessError) as e:
        parser.error(str(e))
