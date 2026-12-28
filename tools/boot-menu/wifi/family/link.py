#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link and audit the arm64e REC guest using the pinned rescan guest as control."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
W = HERE.parent
BASE = runpy.run_path(str(W/'switch/guest/link.py'))
ROOT, PAIR, POWER, ROUTE = (BASE[k] for k in ('ROOT','PAIR','POWER','ROUTE'))
sha, need = ROUTE['sha'], ROUTE['require']


def inputs():
    return {n:sha(HERE/n) for n in ('link.py','stage.py','declarations.py','audit.py')}


def link(kit, stock, tree, net, pen, route, power, control, app, output):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a fresh out/ path')
    before = inputs()
    kernel = kit/'kernel'
    pin = PAIR['desktop_pair'](control,app)
    need(pin['schema']=='desktop-rescan-v1', 'requires original rescan control')
    old = ROUTE['read'](control/'switch.json')
    parent = PAIR['verify'](kit,power)
    radio = ROUTE['verify'](kernel,route,pen,variant=ROUTE['RESUME'])
    need(old['inputs']==BASE['inputs']() and radio['kc']==parent['route']
         and radio['pair']==parent['pen'], 'unpaired inputs')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        for part in ('input','network','probe','recipe/desktop'):
            (work/part).mkdir(parents=True,exist_ok=True)
        obj, driver = POWER['guest'](work/'input',tree,net)
        need(driver==parent['input'], 'changed input driver')
        # Same build as switch/guest/link.py, with a private projection of the
        # C++ family declarations. The shared source and its locks stay intact.
        (work/'recipe/desktop/stage.py').symlink_to(HERE/'stage.py')
        build = runpy.run_path(str(W/'route-guest.py'))['_compile']
        build.__globals__['HERE']=work/'recipe'
        report = build(kernel,stock,tree,net,pen,work/'network',ROUTE['RESUME'],
                       power_object=obj,desktop=True)
        objects = report['objects']
        changes = {k for k,v in objects.items() if old['objects'].get(k)!=v}
        need(objects.keys()==old['objects'].keys() and
             changes=={'station-probe.o','controller-probe.o'} and
             report['transport']==radio['transport'] and report['vtable_report']==radio['vtable_report']
             and report['prelink_count']==old['prelink_count']
             and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi'], 'unexpected KC delta')
        check = work/'probe'
        kc = check/'kc.bin'
        (work/'network/test.kc').rename(kc)
        parser = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
        slots = ROUTE['inspect'](kernel,check,power,parser)
        battery = POWER['check_battery'](kernel,kc)
        need(slots==old['slots'] and battery==old['battery'] and before==inputs()
             and PAIR['desktop_pair'](control,app)==pin, 'changed inputs, slots or power')
        abi = runpy.run_path(str(HERE/'audit.py'))['verify'](parser(kc.read_bytes()))
        result = dict(old, schema='rec-family-v1', inputs=before, control=pin['kc_sha256'],
                      objects=objects, station=objects['station-probe.o'], kc=sha(kc), abi=abi)
        (check/'family.json').write_bytes(ROUTE['encoded'](result))
        check.rename(output)
        print('REC family',result['kc'],abi)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','output'):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    need(not args.output.is_symlink(), 'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
