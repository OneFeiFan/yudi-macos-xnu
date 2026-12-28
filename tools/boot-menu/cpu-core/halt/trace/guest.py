#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Reproduce the deployed KC first, then reuse its unmodified eight driver inputs."""
from pathlib import Path
import json
import os
import plistlib
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
KERNEL = runpy.run_path(str(HERE/'kernel.py'))
ROOT, KIT, pin, need, digest, PRIOR = (KERNEL[n] for n in ('ROOT','KIT','pin','need','digest','PRIOR'))
OUT = ROOT/'out'
WIFI = ROOT/'tools/boot-menu/wifi'
FAMILY = runpy.run_path(str(WIFI/'family/link.py'))
POWER, ROUTE = FAMILY['POWER'], FAMILY['ROUTE']
GUEST = PRIOR['GUEST']
DRV = GUEST.with_name('family.json')
STOCK = ROOT/'private/repro-1212/pair-clean/tools/kc-stock.unpack'
TREE = OUT/'kc-source-1r38lndr'
NET = OUT/'ports-20261212/pad/drivers/common/network/include'
PEN = OUT/'rec-join-1228/local-set/pen'
VERIFY = runpy.run_path(str(ROOT/'source/xnulinux/scripts/verify-hosted-kc.py'))['verify']
PARSER = runpy.run_path(str(KIT/'scripts/fileset_kc.py'))['Kernelcache']


def inputs():
    pin(DRV,'86984179b89f0419b62644621d13cbeffcb3ce5d4f71c183e76922b04cfe7095')
    pin(GUEST,PRIOR['HEAD'])
    proof = ROUTE['read'](DRV)
    need(proof['inputs']==FAMILY['inputs']() and proof['kc']==PRIOR['HEAD'],'family drift')
    meta = ROUTE['kernel_info'](KIT)
    pin(STOCK,meta['stock_sha256'])
    return proof,meta


def reproduce(work):
    proof,meta=inputs()
    for part in ('input','network','recipe/desktop'):
        (work/part).mkdir(parents=True)
    obj,_=POWER['guest'](work/'input',TREE,NET)
    (work/'recipe/desktop/stage.py').symlink_to(WIFI/'family/stage.py')
    build=runpy.run_path(str(WIFI/'route-guest.py'))['_compile']
    build.__globals__['HERE']=work/'recipe'
    report=build(KIT,STOCK,TREE,NET,PEN,work/'network',ROUTE['RESUME'],
                 power_object=obj,desktop=True)
    need(report['objects']==proof['objects'],
         'unrelated driver changed')
    pin(work/'network/test.kc',proof['kc'])
    print('CONTROL',proof['kc'],flush=True)
    return report


def specs(network, meta):
    changes={'XnuEthernet':network/'probe.json','XnuInput':network/'pen.json'}
    return [changes[n] if n in changes else KIT/('drivers/'+n+'.json') for n in meta['drivers']]


def link(work,image,dest):
    proof,meta=inputs()
    network=work/'network'
    pin(network/'test.kc',proof['kc'])
    drivers=specs(network,meta)
    command=[sys.executable,'-B','scripts/kc-build.py',STOCK,image,dest,
             '--keep',*meta['keep'],ROUTE['WLAN'],'--native',*drivers]
    with (work/'link-kc.log').open('w') as log:
        subprocess.run(command,cwd=KIT,check=True,stdout=log,stderr=log)
    print('TRACE KC',digest(dest),flush=True)


def objects(work,meta):
    records={}
    for name,desc in zip(meta['drivers'],specs(work/'network',meta)):
        definition=ROUTE['read'](desc)
        need(definition['bundle']=='org.xnulinux.driver.'+name,'wrong driver spec')
        paths=ROUTE['read'](KIT/definition['objects'])
        objects={Path(o).name:digest(KIT/o) for o in paths}
        need(len(objects)==len(paths)==(5 if name=='XnuEthernet' else 1),'ambiguous object')
        records[name]=objects
    proof=ROUTE['read'](DRV)
    need(records['XnuEthernet']==proof['objects'] and
         records['XnuInput']['XnuInput.o']=='6896877e82075067655001dc483406f9693e23b0d3c15c986bfeb6ebfcf659df',
         'different power, pen, keyboard or wireless input')
    return records


def verify(kc_path):
    proof,meta=inputs()
    hosted=VERIFY(KIT,kc_path,split=True,loans=True)
    kc=PARSER(kc_path.read_bytes())
    old=PARSER(GUEST.read_bytes())
    need(len(kc.entries)==83 and set(kc.entries)==set(old.entries),'fileset changed')

    def segment(image,driver,name):
        section,=[s for s in image.macho(driver)['segments'] if s['name']==name]
        return image.data[section['fileoff']:section['fileoff']+section['filesize']]

    def xml(image):
        section=next(s['sections'][0] for s in image.segments if s['name']=='__PRELINK_INFO')
        first=image.file_offset(section['va'],section['size'])
        return image.data[first:first+section['size']]

    prelink=xml(kc)
    need(prelink==xml(old) and len(plistlib.loads(prelink.split(bytes(1),1)[0])
         ['_PrelinkInfoDictionary'])==proof['prelink_count']==97,'prelink change')
    for driver in hosted['driver_entries']:
        for seg in ('__TEXT','__DATA'):
            need(segment(kc,driver,seg)==segment(old,driver,seg),'changed '+driver+seg)
    slots=ROUTE['slot_check'](kc)
    abi=runpy.run_path(str(WIFI/'family/audit.py'))['verify'](kc)
    battery=POWER['check_battery'](KIT,kc_path)
    need((slots,abi,battery)==(proof['slots'],proof['abi'],proof['battery']),
         'different inherited ABI')
    return dict(hosted=hosted,entries=len(kc.entries),prelink=97,unchanged_prelink=True,
                vtable=slots,family=abi,battery=battery)
