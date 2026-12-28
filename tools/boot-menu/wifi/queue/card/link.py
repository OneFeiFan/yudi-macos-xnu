#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the 26B123 wireless controller, retaining the other matched objects."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'init/link.py'))
MEDIA = runpy.run_path(str(HERE.parent/'media/link.py'))
PREVIOUS_MENU='c9333bbca7ca4d052a61c3792650c586cf7c1ff39325b3c78bb0f4abfe8f3eec'
PREVIOUS_KC='c98763117a056c1a6e19e51e3b8d7dd0be001143addaccbc9b2a3257ad19d448'
ROOT, W, ROUTE, need, sha, PAIR, POWER = (BASE[k] for k in ('ROOT','W','ROUTE','need','sha','PAIR','POWER'))


def inputs():
    return {**MEDIA['inputs'](), **{'card/'+n:sha(HERE/n) for n in ('link.py','stage.py','card.inc','audit.py')}}


def link(kit,stock,tree,net,pen,route,power,control,app,previous,output):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a new directory under out/')
    before=inputs()
    MEDIA['check'](kit/'kernel',stock)
    need(sha(previous/'menu.json')==PREVIOUS_MENU and sha(previous/'kc.bin')==PREVIOUS_KC, 'changed media desktop')
    base=ROUTE['read'](previous/'menu.json')
    need(base['inputs']==MEDIA['inputs']() and base['kc']==PREVIOUS_KC, 'prior inputs drifted')
    kernel=kit/'kernel'
    parent=PAIR['verify'](kit,power)
    radio=ROUTE['verify'](kernel,route,pen,variant=ROUTE['RESUME'])
    need(radio['kc']==parent['route'] and radio['pair']==parent['pen'] and
         PAIR['desktop_pair'](control,app)['kc_sha256']==base['control'],'unpaired prerequisites')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        for part in ('input','network','result/guest','recipe/desktop'):
            (work/part).mkdir(parents=True,exist_ok=True)
        obj,driver=POWER['guest'](work/'input',tree,net)
        need(driver==parent['input'] and sha(obj)==base['unchanged_input'],'changed input driver')
        (work/'recipe/desktop/stage.py').symlink_to(HERE/'stage.py')
        compile_wifi=runpy.run_path(str(W/'route-guest.py'))['_compile']
        compile_wifi.__globals__['HERE']=work/'recipe'
        report=compile_wifi(kernel,stock,tree,net,pen,work/'network',ROUTE['RESUME'],
                            power_object=obj,desktop=True)
        objects=report['objects']
        need(objects.keys()==base['objects'].keys() and
             {k for k,v in objects.items() if base['objects'][k]!=v}=={'controller-probe.o'} and
             report['transport']==radio['transport'] and report['vtable_report']==radio['vtable_report']
             and report['prelink_count']==base['prelink_count']
             and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi'],'unexpected KC delta')
        dest=work/'result'
        probe=dest/'guest'
        kc=probe/'kc.bin'
        (work/'network/test.kc').rename(kc)
        parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
        image=parser(kc.read_bytes())
        runpy.run_path(str(HERE/'audit.py'))['check'](parser,stock,image)
        need(ROUTE['inspect'](kernel,probe,power,parser)==base['slots']
             and POWER['check_battery'](kernel,kc)==base['battery']
             and runpy.run_path(str(HERE.parent/'reporter/audit.py'))['verify'](image)==base['abi']
             and runpy.run_path(str(HERE.parent/'logger/audit.py'))['verify'](image,True)==base['logger']
             and runpy.run_path(str(HERE.parent/'assoc/audit.py'))['check'](
                   image,parser(stock.read_bytes()))==base['power_request'],'ABI or pairing drift')
        need(runpy.run_path(str(W/'wcl-check.py'))['inspect'](kernel,stock)==base['wcl']
             and before==inputs() and sha(previous/'kc.bin')==PREVIOUS_KC
             and sha(previous/'menu.json')==PREVIOUS_MENU,'WCL ABI or input drift')
        need(b'YudiWifi: first BSD attached after' in image.data and
             b'YudiWifi: first BSD retired expired=' in image.data,'missing attach policy')
        result=dict(base,schema='rec-queue-bsd-v1',inputs=before,previous=base['previous'],objects=objects,
                    kc=sha(kc),station=objects['station-probe.o'],installed=False)
        (probe/'menu.json').write_bytes(ROUTE['encoded'](result))
        lock=dict(schema='desktop-bsd-v1',kc_sha256=result['kc'],receipt_sha256=sha(probe/'menu.json'))
        (dest/'desktop.lock.json').write_bytes(ROUTE['encoded'](lock))
        dest.rename(output)
        print('REC CARD',lock,'controller',objects['controller-probe.o'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','previous','output'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
