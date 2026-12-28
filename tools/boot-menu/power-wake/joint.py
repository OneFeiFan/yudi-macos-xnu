#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the Wi-Fi 15 link with power in XnuInput. Never alter a source KC."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import sys
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
WIFI=HERE.parent/'wifi'
R=runpy.run_path(str(WIFI/'route-guest.py'))
P=runpy.run_path(str(HERE/'stage.py'))
require,sha=R['require'],R['sha']


def compare(kernel,base,new):
    parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    before,after=[parser(p.read_bytes()) for p in (base,new)]
    require(set(before.entries)==set(after.entries) and len(after.entries)==83,'fileset changed')
    def parts(image,name):
        return {s['name']:image.data[s['fileoff']:s['fileoff']+s['filesize']]
                for s in image.macho(R['PREFIX']+name)['segments'] if s['name']!='__LINKEDIT'}
    same=[]
    for name in R['DRIVERS'][:-1]:
        left,right=parts(before,name),parts(after,name)
        changed=[k for k in left.keys()|right.keys() if left.get(k)!=right.get(k)]
        require(not changed and left, 'different driver '+name+' '+str(changed))
        same.append(name)
    text=parts(after,'XnuInput')['__TEXT']
    require(all(k in text for k in (b'YudiBatteryPercent\0',b'YudiPowerHostUTC\0',
            b'xnulinux Pen\0',b'xnulinux Keyboard\0',
            bytes.fromhex('050d0902a1010920a10009420944095a0932'))),'missing power or HID')
    return dict(unchanged=same,slots=R['slot_check'](after),battery=P['check_battery'](kernel,new))


def build(kit,stock,tree,net,anland,vulkan,pen,route,out):
    kernel=kit/'kernel'
    require(ROOT/'out' in out.parents and not out.exists() and not out.is_symlink(),'use a fresh out/ path')
    base=R['verify'](kernel,route,pen,variant=R['RESUME'])
    sources=R['_sources'](R['RESUME'])
    require(sources==base['inputs'],'unpaired wireless sources')
    headers={name:sha(HERE/name) for name in ('host.h','guest.h','wire.h','stage.py','joint.py')}
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as directory:
        w=Path(directory)
        for name in ('network','input','bridge','pair'):
            (w/name).mkdir()
        obj,driver=P['guest'](w/'input',tree,net)
        host=P['host'](w/'bridge',kit,anland,vulkan)
        report=R['_compile'](kernel,stock,tree,net,pen,w/'network',R['RESUME'],power_object=obj)
        dest=w/'pair'
        (w/'network/test.kc').rename(dest/'kc.bin')
        (w/'bridge/power/display-bridge').rename(dest/'display-bridge')
        require(report['objects']==base['objects'] and report['transport']==base['transport']
                and report['vtable_report']==base['vtable_report']
                and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi']
                and report['prelink_count']==base['prelink_count'],'unreviewed network link')
        checks=compare(kernel,route/'kc.bin',dest/'kc.bin')
        require(checks['slots']==base['slot_checks'],'HID or wireless slot change')
        require(all(sha(HERE/k)==v for k,v in headers.items()) and R['_sources'](R['RESUME'])==sources,
                'sources changed while compiling')
        receipt=dict(schema='power-wifi15-v1', deployed=False,paired_route=sha(route/'route.json'),
                     route=base['kc'],power=headers,bridge=host,input=driver,kc=sha(dest/'kc.bin'),
                     fileset=checks,kit=base['kit_manifest'],stock=base['stock'],pen=base['pair'])
        (dest/'power.json').write_bytes(R['encoded'](receipt))
        lock=HERE/'joint.lock.json'
        if lock.exists():
            runpy.run_path(str(HERE/'pair.py'))['verify'](kit,dest)
        dest.rename(out)
        print('joint power candidate',receipt['kc'],host['bridge'],sha(out/'power.json'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ('kit','stock','tree','net','anland','vulkan','pen','route','out'):
        parser.add_argument(k,type=Path)
    args=parser.parse_args()
    require(not args.out.is_symlink(),'symlinked output')
    build(**{k:v.resolve() for k,v in vars(args).items()})
