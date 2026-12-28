#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the actual selection, preflight and paired rollback on ordinary files only."""
import json
from pathlib import Path
import runpy
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIX = runpy.run_path(str(ROOT/'tests/test_rec_joint_home_live.py'))
BEFORE = ROOT/'out/rec-home-1228/candidate'
POLICY = FIX['HOME']
DEFAULT = ROOT/'out/rec-wifi-bsd-1874/candidate'


def compare(target):
    old,new = (json.loads((d/'build.json').read_bytes()) for d in (BEFORE,target))
    assert old['launcher']==FIX['SAME']['HOME'] and old['recovery']==POLICY['IMAGE']
    assert old['archive']==FIX['SAME']['ARCHIVES'][old['launcher']]
    assert old['boot']==new['boot'] and old['selector']==new['selector']==POLICY['SELECTOR']
    assert new['schema']=='joint-bsd-v1' and new['paired'] and new['matched']['desktop']=='desktop-bsd-v1'
    assert new['kc']=='98ab5934c368bbf1e92595c4f9a7f08eb733196309bba51d9e740bdac95eb22d'
    a,b = FIX['payload'](BEFORE,old['archive']),FIX['payload'](target,new['archive'])
    assert a.keys()==b.keys() and len(b)==82
    changed={k for k in b if a[k]!=b[k]}
    print('archive changes',sorted(changed),'probe',b['./boot-probe.sh'],flush=True)
    assert changed=={'./'+name for name in ('firmware/kc.bin','boot-probe.sh','start.sh',
                                             'sha256.installed','REC-INPUT.json','REC-INPUT.sha256')}
    assert b['./firmware/kc.bin']==new['kc'] and b['./start.sh']==new['launcher']
    assert old['ramdisk'].keys()==new['ramdisk'].keys()
    assert {k for k in new['ramdisk'] if old['ramdisk'][k]!=new['ramdisk'][k]}=={'system/bin/yudi-recovery.sh'}
    print('only the REC launch script changed in ramdisk; identities',new['launcher'],new['recovery'],new['archive'],flush=True)
    return old,new


def check(target):
    old,new = compare(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as td:
        FIX['KIT']['simulate'](Path(td),target,previous_pair=(BEFORE,old['launcher'],old['recovery']))


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    check(Path(sys.argv[1]).resolve() if len(sys.argv)==2 else DEFAULT)
