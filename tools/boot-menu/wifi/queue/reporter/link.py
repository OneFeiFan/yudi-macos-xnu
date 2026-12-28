#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link the reporter and work queue in one optional guest. No device changes."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
QUEUE = runpy.run_path(str(HERE.parent/'link.py'))
ROOT,ROUTE,need,sha = (QUEUE[k] for k in ('ROOT','ROUTE','need','sha'))


def inputs():
    return dict({n:sha(HERE.parent/n) for n in ('link.py','stage.py','owner.inc','audit.py')},
                **{'reporter/'+n:sha(HERE/n) for n in ('link.py','stage.py','reporter.inc','audit.py')})


def link(kit, stock, tree, net, pen, route, power, control, app, output, family):
    need(ROOT/'out' in output.parents and not output.exists(), 'use a fresh out/ path')
    output.parent.mkdir(parents=True,exist_ok=True)
    # Fresh module namespace. Inherit all input and paired KC checks; only
    # select a different recipe, source digest list and ABI audit.
    build = runpy.run_path(str(HERE.parent/'link.py'))['link']
    build.__globals__.update(HERE=HERE,inputs=inputs)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        candidate = Path(tmp)/'probe'
        build(kit,stock,tree,net,pen,route,power,control,app,candidate,family)
        old = candidate/'queue.json'
        info = ROUTE['read'](old)
        need(info['schema']=='rec-queue-v1' and info['inputs']==inputs()
             and info['kc']==sha(candidate/'kc.bin') and 'CommonFaultReporter' in info['abi'],
             'incomplete reporter receipt')
        info['schema']='rec-queue-reporter-v1'
        (candidate/'reporter.json').write_bytes(ROUTE['encoded'](info))
        old.unlink()
        candidate.rename(output)
        print('REC queue reporter',info['kc'])


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','output'):
        cli.add_argument(name,type=Path)
    cli.add_argument('--family',type=Path,default=ROOT/'out/rec-airfix-1228/native/guest')
    args = cli.parse_args()
    need(not args.output.is_symlink(), 'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
