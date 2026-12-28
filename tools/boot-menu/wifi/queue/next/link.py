#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link one private 26B123 test KC. This output is not an installable pair."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE=Path(__file__).resolve().parent
W=HERE.parent.parent
ON=runpy.run_path(str(HERE.parent/'assoc/link.py'))
ROOT, ROUTE, need, sha=(ON[k] for k in ('ROOT','ROUTE','need','sha'))
PAIR, POWER=(ON['LOGGER'][k] for k in ('PAIR','POWER'))
verify=runpy.run_path(str(HERE.parent/'assoc/check.py'))['verify']


def inputs():
    return {**ON['inputs'](), 'approve/producer/permit.inc':sha(W/'approve/producer/permit.inc'),
            'wcl-check.py':sha(W/'wcl-check.py'),
            **{'next/'+n:sha(HERE/n) for n in ('link.py','stage.py','menu.inc')}}


def link(kit,stock,tree,net,pen,route,power,control,app,output,on):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a new out/ directory')
    kernel=kit/'kernel'
    profile=verify(on,app)
    base=ROUTE['read'](on/'on.json')
    before=inputs()
    pin=PAIR['desktop_pair'](control,app)
    need(pin['schema']=='desktop-rescan-v1' and pin['kc_sha256']==base['control'] and
         base['inputs']==ON['inputs'](), 'wrong parent sources or control')
    parent=PAIR['verify'](kit,power)
    radio=ROUTE['verify'](kernel,route,pen,variant=ROUTE['RESUME'])
    need(radio['kc']==parent['route'] and radio['pair']==parent['pen'],'unpaired inputs')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        for part in ('input','network','probe','recipe/desktop'):
            (work/part).mkdir(parents=True,exist_ok=True)
        obj,driver=POWER['guest'](work/'input',tree,net)
        need(driver==parent['input'] and sha(obj)==base['unchanged_input'],'changed input driver')
        (work/'recipe/desktop/stage.py').symlink_to(HERE/'stage.py')
        build=runpy.run_path(str(W/'route-guest.py'))['_compile']
        build.__globals__['HERE']=work/'recipe'
        report=build(kernel,stock,tree,net,pen,work/'network',ROUTE['RESUME'],
                     power_object=obj,desktop=True)
        objects=report['objects']
        need(objects.keys()==base['objects'].keys() and
             {k for k,v in objects.items() if base['objects'][k]!=v}=={'station-probe.o'} and
             report['transport']==radio['transport'] and report['vtable_report']==radio['vtable_report']
             and report['prelink_count']==base['prelink_count']
             and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi'],'unexpected KC delta')
        probe=work/'probe'
        kc=probe/'kc.bin'
        (work/'network/test.kc').rename(kc)
        parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
        image=parser(kc.read_bytes())
        need(ROUTE['inspect'](kernel,probe,power,parser)==base['slots']
             and POWER['check_battery'](kernel,kc)==base['battery']
             and runpy.run_path(str(HERE.parent/'reporter/audit.py'))['verify'](image)==base['abi']
             and runpy.run_path(str(HERE.parent/'logger/audit.py'))['verify'](image,True)==base['logger']
             and runpy.run_path(str(HERE.parent/'assoc/audit.py'))['check'](
                   image,parser(stock.read_bytes()))==base['power_request'],'ABI or pairing drift')
        contract=runpy.run_path(str(W/'wcl-check.py'))['inspect'](kernel,stock)
        need(contract['slots']['setWCL_SCAN_REQ']==614 and contract['slots']['setWCL_ASSOCIATE']==615
             and before==inputs() and verify(on,app)==profile and PAIR['desktop_pair'](control,app)==pin,
             'WCL ABI or input drift')
        result=dict(base,schema='rec-queue-menu-v1',inputs=before,on_kc=base['kc'],objects=objects,
                    station=objects['station-probe.o'],kc=sha(kc),wcl=contract,installed=False)
        (probe/'menu.json').write_bytes(ROUTE['encoded'](result))
        probe.rename(output)
        print('REC WCL menu',result['kc'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','output'):
        cli.add_argument(name,type=Path)
    cli.add_argument('--on',type=Path,default=ROOT/'out/rec-wifi-assoc/guest')
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
