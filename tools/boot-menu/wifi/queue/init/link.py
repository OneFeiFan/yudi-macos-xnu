#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a distinct native menu KC and a detached desktop identity, never deploy."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
MENU = runpy.run_path(str(HERE.parent / 'next/link.py'))
ROOT, W, ROUTE, need, sha, PAIR, POWER = (MENU[k] for k in ('ROOT','W','ROUTE','need','sha','PAIR','POWER'))
PARENT = '2ee97748d8a84378edb7e9dca4ccf3012b1883bc6309c09d62729bfb7d284f07'
RECEIPT = '3a3231d8fd22417e48b1dee0fd88350c0b54a4d817559121a99db30e50399a61'


def inputs():
    return {**MENU['inputs'](), **{'init/'+n:sha(HERE/n) for n in ('link.py','stage.py')}}


def link(kit,stock,tree,net,pen,route,power,control,app,output,on,menu):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a new out/ directory')
    kernel = kit/'kernel'
    before = inputs()
    profile = MENU['verify'](on,app)
    need(sha(menu/'menu.json')==RECEIPT and sha(menu/'kc.bin')==PARENT,'unexpected menu input')
    base = ROUTE['read'](menu/'menu.json')
    pin = PAIR['desktop_pair'](control,app)
    need(pin['schema']=='desktop-rescan-v1' and pin['kc_sha256']==base['control'] and
         base['kc']==PARENT and base['inputs']==MENU['inputs']() and base['on_kc']==profile['kc_sha256'],
         'incorrect native menu sources or control')
    parent = PAIR['verify'](kit,power)
    radio = ROUTE['verify'](kernel,route,pen,variant=ROUTE['RESUME'])
    need(radio['kc']==parent['route'] and radio['pair']==parent['pen'],'unpaired inputs')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        for part in ('input','network','result/guest','recipe/desktop'):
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
        need(ROUTE['inspect'](kernel,probe,power,parser)==base['slots']
             and POWER['check_battery'](kernel,kc)==base['battery']
             and runpy.run_path(str(HERE.parent/'reporter/audit.py'))['verify'](image)==base['abi']
             and runpy.run_path(str(HERE.parent/'logger/audit.py'))['verify'](image,True)==base['logger']
             and runpy.run_path(str(HERE.parent/'assoc/audit.py'))['check'](
                   image,parser(stock.read_bytes()))==base['power_request'],'ABI or pairing drift')
        need(runpy.run_path(str(W/'wcl-check.py'))['inspect'](kernel,stock)==base['wcl']
             and before==inputs() and MENU['verify'](on,app)==profile
             and PAIR['desktop_pair'](control,app)==pin,'WCL ABI or input drift')
        new=sha(kc)
        result=dict(base,schema='rec-queue-init-v1',inputs=before,menu_kc=PARENT,objects=objects,
                    kc=new,installed=False)
        (probe/'menu.json').write_bytes(ROUTE['encoded'](result))
        lock=dict(schema='desktop-init-v1',kc_sha256=new,receipt_sha256=sha(probe/'menu.json'))
        (dest/'desktop.lock.json').write_bytes(ROUTE['encoded'](lock))
        projected=work/'network/tree/tools/boot-menu/wifi'
        pins=runpy.run_path(str(HERE/'stage.py'))['PINS']
        files={k:sha(projected/k) for k in pins}
        need({k for k in files if files[k]!=pins[k]}=={'controller-probe.cpp'},'wrong source delta')
        deps=dict(menu=PARENT,menu_receipt=RECEIPT,lock_sha256=sha(dest/'desktop.lock.json'),
                  old_files=pins,new_files=files,old_controller=base['objects']['controller-probe.o'],
                  new_controller=objects['controller-probe.o'], unchanged_station=base['station'],
                  new=lock,installed=False)
        (dest/'dependencies.json').write_bytes(ROUTE['encoded'](deps))
        dest.rename(output)
        print('REC controller init',new,lock['receipt_sha256'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','output'):
        cli.add_argument(name,type=Path)
    cli.add_argument('--on',type=Path,default=ROOT/'out/rec-wifi-assoc/guest')
    cli.add_argument('--menu',type=Path,default=ROOT/'out/rec-wifi-next-1228/guest')
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
