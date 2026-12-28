#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate a queue-first native KC without changing the active selection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
MENU=HERE.parents[2]
PIN='7e8aff3cb82df648c360f5d4c2c5cc2697616c1553503ccef053374aee19b777'


def need(ok,why):
    if not ok:
        raise ValueError('desktop-init: '+why)


def lock():
    path=HERE/'desktop.lock.json'
    need(path.is_file() and not path.is_symlink(),'missing lock')
    contents=path.read_bytes()
    need(sha256(contents).hexdigest()==PIN,'changed supplemental lock')
    return json.loads(contents)


def desktop(base):
    """Overlay only KC, receipt and schema. Leave the base mapping intact."""
    return dict(base,**lock())


def verify(folder,app,pair=None):
    if pair is None:
        pair=runpy.run_path(str(MENU/'power-wake/pair.py'))
    sha=pair['sha']
    need(folder.is_dir() and not folder.is_symlink() and
         {f.name for f in folder.iterdir()}=={'kc.bin','menu.json'} and
         all(p.is_file() and not p.is_symlink() for p in folder.iterdir()),'expected kc.bin and menu.json')
    profile=desktop(pair['desktop_lock']())
    receipt=(folder/'menu.json').read_bytes()
    need(sha256(receipt).hexdigest()==profile['receipt_sha256'] and
         sha(folder/'kc.bin')==profile['kc_sha256'],'unexpected KC or receipt')
    r=json.loads(receipt)
    power=pair['locked']()
    need(r['schema']=='rec-queue-init-v1' and r['installed'] is False and
         r['menu_kc']=='2ee97748d8a84378edb7e9dca4ccf3012b1883bc6309c09d62729bfb7d284f07' and
         r['objects']['controller-probe.o']=='ab5890fef179140a0d9777c1b2e5a5eeef71d26c1abecefb9ee12df253d3e6c5' and
         r['on_kc']=='2da6c60fa8a5845152a3bf51e5d73bc26f2cb31f8d3f6054703dbde9d6fb090c' and r['wcl']['slots']['setWCL_SCAN_REQ']==614 and
         r['wcl']['slots']['setWCL_ASSOCIATE']==615 and r['deployed'] is False and
         r['kc']==profile['kc_sha256'] and r['pinned']==pair['desktop_client'](app) and
         r['control']==pair['rescan_lock']()['kc_sha256'] and
         r['family']==pair['family_lock']()['kc_sha256'] and
         r['pinned']['parent_kc']==profile['parent_kc']==power['kc_sha256'] and
         r['unchanged_input']==power['power_object'] and
         r['station']==r['objects']['station-probe.o'] and
         sha(MENU/'wifi/desktop/decision.h')==profile['decision'],'power, input or desktop mismatch')
    need(r['logger']['imports']==6 and r['power_request']==dict(request=24,controller_slot=418,
         notification_slot=366,event=1,change_supported=False,runtime_checked=False) and
         {k:v['slots'] for k,v in r['abi'].items()}==
         {'IO80211Controller':471,'IO80211InfraProtocol':684,'IO80211WorkQueue':6,'CommonFaultReporter':42}
         and all(not v['mismatches'] for v in r['abi'].values()),'different ABI')
    return profile


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    cli.add_argument('app',type=Path)
    args=cli.parse_args()
    print(json.dumps(verify(args.folder,args.app),sort_keys=True))
