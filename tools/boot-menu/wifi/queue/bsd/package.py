#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Seal the reviewed cold-attach KC, REC launcher and per-device archive together."""
import argparse
import json
import os
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
DAY=HERE.parents[2]/'joint-day'
P=runpy.run_path(str(DAY/'build.py'))
HOME=runpy.run_path(str(DAY/'home/menu.py'))
G=runpy.run_path(str(DAY/'guard.py'))
IMAGE=runpy.run_path(str(DAY/'image.py'))
CACHE, M, need, sha, write=(P[k] for k in ('CACHE','MENU','require','sha','write'))
encode=CACHE['encode']
INDEX='a9d13af09a05896d570a40c22f63abd0ea1caf135c396a8466c8faf72af2e30b'
BASE='84229e3ca2d1af392dc416bfd30ff7a82200b12f557109458a992e1c7d2e50dc'
PIN='45438345f97ac3578c1f64ef0d2f001c4dfd55842820c051e5ba34245f367f06'
API='desktop-bsd-v1'


def replace(path,old,new,count=1):
    data=path.read_text()
    need(data.count(old)==count, 'unexpected template '+path.name+': '+old[:18])
    path.write_text(data.replace(old,new))


def bind(kit,inputs,guest,changes):
    # All changes target a fresh, validated installation tree. The earlier
    # installer and its rollback files remain byte-identical.
    need(sha(kit/'SHA256SUMS')==BASE and sha(guest/'desktop.lock.json')==PIN,'unknown base or KC lock')
    profile=json.loads((guest/'desktop.lock.json').read_bytes())
    old=CACHE['KC']
    new=profile['kc_sha256']
    need(profile['schema']==API and sha(guest/'guest/kc.bin')==new and
         sha(guest/'guest/menu.json')==profile['receipt_sha256'],'KC/receipt mismatch')
    report=json.loads((guest/'guest/menu.json').read_bytes())
    link=runpy.run_path(str(HERE/'link.py'))
    need(report['previous']==old and report['inputs']==link['inputs'](),'link recipe drift')
    for name in ('kc.bin','menu.json'):
        (inputs/'desktop'/name).write_bytes((guest/'guest'/name).read_bytes())
    w=kit/M/'wifi'
    leaf=w/'queue/init'
    script=leaf/'check.py'
    lock=leaf/'desktop.lock.json'
    was=sha(lock)
    lock.write_bytes((guest/'desktop.lock.json').read_bytes())
    replace(script,was,PIN)
    replace(script,'rec-queue-init-v1','rec-queue-bsd-v1')
    replace(script,"r['installed'] is False",f"r['previous']=='{old}' and r['installed'] is False")
    # Only this installer selects the new pinned station. Old kits retain their own locks.
    api=kit/'device-launch/bind-candidate.py'
    replace(api,old,new,3)
    replace(api,was,PIN)
    replace(api,'desktop-init-v1',API,2)
    local=kit/M/'rec-local.py'
    replace(local,old,new)
    replace(local,'desktop-init-v1',API)
    proj=inputs/'projection'
    runner=proj/P['LAUNCH']
    cfg=proj/'switch.json'
    menu=leaf/'menu.lock.json'
    prior=sha(menu)
    session=json.loads(menu.read_bytes())
    record=json.loads(cfg.read_bytes())
    need(session['kc']==record['checks']['KC']==old and sha(cfg)==HOME['SWITCH'] and
         sha(runner)==session['launcher'] and record['desktop']==was,'stale menu')
    replace(runner,old,new)
    changes[P['LAUNCH']]=runner.read_bytes()
    session['launcher']=record['files'][P['LAUNCH']]=sha(runner)
    session['kc']=record['checks']['KC']=new
    record['desktop']=PIN
    cfg.write_bytes(encode(record))
    session['projection']=sha(cfg)
    menu.write_bytes(encode(session))
    release=w/'switch/menu/release.py'
    replace(release,prior,sha(menu))
    need(runpy.run_path(str(release))['projection'](proj)==record,'wrong release')
    pair=runpy.run_path(str(kit/M/'power-wake/pair.py'))
    need(pair['desktop_pair'](inputs/'desktop',inputs/'client')==pair['desktop_lock'](new),'desktop drift')
    (kit/'SHA256SUMS').write_text(''.join(f'{v}  ./{k}\n' for k,v in sorted(P['inventory'](kit).items())))
    return new


def build(cache,menu,guest,output):
    need(P['ROOT']/'out' in output.parents,'use a fresh build directory in out/')
    with CACHE['fresh'](output) as dest:
        tmp=dest.parent
        inputs,kit,image=tmp/'inputs',dest/'installer',dest/'image'
        meta=CACHE['unpack'](cache,INDEX,inputs)
        P['KIT']['materialize'](kit,inputs/'components')
        changes,_=P['project'](kit,inputs/'projection',inputs,P['pen'](None,tmp,home=True),home=menu)
        G['apply'](kit,reclaim=True,home=True)
        new=bind(kit,inputs,guest,changes)
        result=IMAGE['assemble'](inputs/'image',image,changes)
        need(result['previous']==CACHE['REC'] and result['proof']['entries']==4422 and
             result['recovery']==sha(image/'recovery.img'),'wrong REC packaging')
        result.update(P['runtime'](kit,inputs,image,dest/'prepared',meta['binding'],home=True,desktop=API))
        result.update(schema='joint-bsd-v1',boot=P['BOOT'],kc=new,installer=sha(kit/'SHA256SUMS'),
                      selector=HOME['SELECTOR'],deployed=False,paired=True)
        write(dest/'build.json',encode(result))
        print('paired',result['recovery'],result['launcher'],result['archive'])


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('cache','menu','guest','output'):
        parser.add_argument(key,type=Path)
    args=parser.parse_args()
    need(not args.output.is_symlink(),'linked output')
    build(**{k:v.resolve() for k,v in vars(args).items()})
