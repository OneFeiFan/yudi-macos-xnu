#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the already-on fallback on the exact, checked logger candidate."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE=Path(__file__).resolve().parent
LOGGER=runpy.run_path(str(HERE.parent/'logger/link.py'))
ROOT,ROUTE,need,sha=(LOGGER[k] for k in ('ROOT','ROUTE','need','sha'))


def inputs():
    return {**LOGGER['inputs'](),
            **{'assoc/'+n:sha(HERE/n) for n in ('link.py','stage.py','already-on.inc','audit.py')}}


def link(kit, stock, tree, net, pen, route, power, control, app, output, publish, logger):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a fresh out/ path')
    previous=ROUTE['read'](logger/'logger.json')
    need(previous['schema']=='rec-queue-logger-v1' and
         sha(logger/'logger.json')=='9ec1eeeaec7f28472a97c249d3ba6e8d96e566c99b754f2f554afe6bd5cb6d9c' and
         sha(logger/'kc.bin')==previous['kc']=='eca56d92574eb9f7aebb8cbe73d47133f043bbdfad8484d9b5ef8635b2845a29'
         and previous['inputs']==LOGGER['inputs'](),'changed logger guest')
    # A private runpy namespace selects the derived projection, retaining
    # all upstream signing-input, power, workloop and paired logger checks.
    build=runpy.run_path(str(HERE.parent/'logger/link.py'))['link']
    build.__globals__.update(HERE=HERE,inputs=inputs)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        candidate=Path(tmp)/'probe'
        build(kit,stock,tree,net,pen,route,power,control,app,candidate,publish)
        old=candidate/'logger.json'
        info=ROUTE['read'](old)
        need(previous.keys()==info.keys() and
             {k for k,v in previous.items() if info[k]!=v}=={'inputs','objects','kc'} and
             previous['objects'].keys()==info['objects'].keys() and
             {k for k,v in previous['objects'].items() if info['objects'][k]!=v}=={'controller-probe.o'}
             and info['inputs']==inputs() and info['kc']==sha(candidate/'kc.bin'),
             'changed station, inputs or ABI')
        parser=runpy.run_path(str(kit/'kernel/scripts/fileset_kc.py'))['Kernelcache']
        info['power_request']=runpy.run_path(str(HERE/'audit.py'))['check'](
            parser((candidate/'kc.bin').read_bytes()),parser(stock.read_bytes()))
        info.update(schema='rec-queue-on-v1',logger_kc=previous['kc'])
        (candidate/'on.json').write_bytes(ROUTE['encoded'](info))
        old.unlink()
        candidate.rename(output)
        print('REC already-on',info['kc'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','output'):
        cli.add_argument(name,type=Path)
    cli.add_argument('--publish',type=Path,default=ROOT/'out/rec-wifi-next/guest')
    cli.add_argument('--logger',type=Path,default=ROOT/'out/rec-wifi-logger/guest')
    args=cli.parse_args()
    need(not args.output.is_symlink(), 'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
