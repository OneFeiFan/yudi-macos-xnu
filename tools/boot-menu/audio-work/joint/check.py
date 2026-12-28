#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compare a joint build against archived inputs, never changing either side."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
BUILD=runpy.run_path(str(HERE/'build.py'))
ROOT, MENU, POWER=(BUILD[k] for k in ('ROOT','MENU','POWER'))
check, digest=BUILD['check'], BUILD['digest']


def read(path):
    return json.loads(path.read_bytes())


def verify(pair, audio, route, power, menu):
    j=read(pair/'joint.json')
    a=read(audio/'arc.json')
    r=read(route/'route.json')
    m=read(menu/'audio-menu.json')
    p=read(power/'power.json')
    lock=read(POWER/'joint.lock.json')
    b=p['bridge']
    check(digest(power/'power.json')==lock['receipt_sha256'] and
          p['kc']==lock['kc_sha256']==j['parents']['current_kc_without_audio'],'wrong power pair')
    check(j['parents']['power']==b['bridge']==lock['bridge_sha256']==digest(power/'display-bridge'),
          'wrong power bridge')
    check(j['parents']['audio']==a['artifacts']['display-bridge']==BUILD['ROUTE']['BRIDGE']
          ==r['reference_bridge']==digest(audio/'display-bridge'),'wrong audio bridge')
    check(j['owner']==m['launcher']['script']==m['files']['yudi-recovery-audio.sh']
          ==digest(menu/'yudi-recovery-audio.sh'),'different owner script')
    check(j['power_source']==b['source'] and j['base']==a['patched']==r['base'] and
          j['route']==r['route'] and j['flags']==BUILD['FLAGS'],'different projection')
    check(j['runtime']==a['runtime']==b['runtime'] and j['libs']==a['libs'] and
          j['tablet']==a['tablet']==b['anland'] and
          j['vulkan_headers']==a['vulkan_headers']==b['vulkan_headers'],'different library or header inputs')
    for prior in (a,r,b,m['launcher']):
        for key,val in prior['inputs'].items():
            check(j['inputs'].get(key)==val,'different source '+key)
    for name,val in p['power'].items():
        if name in ('host.h','wire.h','stage.py'):
            check(j['inputs'][str((POWER/name).relative_to(ROOT))]==val,'different power source '+name)
    for name,sha in j['inputs'].items():
        key=Path(name)
        check(not key.is_absolute() and '..' not in key.parts and digest(ROOT/key)==sha,'source '+name)
    for name in ('display-bridge','yudi-native-display'):
        check(j['artifacts'][name]==digest(pair/name),'changed '+name)
    symbols=runpy.run_path(str(MENU/'check-runtime.py'))['symbols']
    old, wake, new=(symbols(d/'display-bridge')[0] for d in (audio,power,pair))
    check(old|wake==new and len(new)==j['abi']['strong_imports'],'combined import mismatch')
    check(j['union']==sha256(('\n'.join(sorted(new))+'\n').encode()).hexdigest(),'different symbols')
    check(j['installable'] is False and j['deployed'] is False,'not an installation receipt')
    print('Matched',len(j['inputs']),'sources, one owner,',len(j['libs']),'runtime libraries')
    print('Strong imports: audio',len(old),'power',len(wake),'joint',len(new),'union only')
    print('Bridge',j['artifacts']['display-bridge'],'Native',j['artifacts']['yudi-native-display'])


if __name__=='__main__':
    cli=ArgumentParser(description=__doc__)
    for name in ('pair','audio','route','power','menu'):
        cli.add_argument(name,type=Path)
    verify(**vars(cli.parse_args()))
