#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise only the BSD -> IEEE 802.11 transition. No device access."""
from pathlib import Path
import json
import runpy
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
T=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/queue/media/transition.py'))
FIX=runpy.run_path(str(ROOT/'tests/test_rec_joint_home_live.py'))
SERVICE=runpy.run_path(str(ROOT/'tests/test_rec_joint_home_service.py'))


def check(prior, target, *, privacy=False):
    old,new=(json.loads((d/'build.json').read_bytes()) for d in (prior,target))
    for k,expected in [('launcher','NOW'),('recovery','OLD')]:
        assert old[k]==T[expected]
    for k,expected in [('launcher','NEXT'),('recovery','NEW'),('archive','ARCHIVE'),('kc','KC')]:
        assert new[k]==T[expected]
    assert old['boot']==new['boot'] and old['selector']==new['selector']==FIX['HOME']['SELECTOR']
    assert old['archive']==T['PRIOR']['ARCHIVE'] and old['kc']==T['PRIOR']['KC']
    assert new['paired'] and new['matched']['desktop']=='desktop-bsd-v1'
    a,b=FIX['payload'](prior,old['archive']),FIX['payload'](target,new['archive'])
    assert a.keys()==b.keys() and len(b)==82 and b['./firmware/kc.bin']==T['KC']
    expected={'./'+k for k in (
            'firmware/kc.bin','boot-probe.sh','start.sh','sha256.installed','REC-INPUT.json','REC-INPUT.sha256')}
    if privacy:
        expected.add('./rec-wifi/radio.sh')
    assert {k for k in b if a[k]!=b[k]}==expected
    assert old['ramdisk'].keys()==new['ramdisk'].keys()
    assert {k for k in new['ramdisk'] if old['ramdisk'][k]!=new['ramdisk'][k]}=={'system/bin/yudi-recovery.sh'}
    assert (target/'service/recovery-a.sh').read_bytes()==T['script']()
    print('paired runtime delta',sorted(expected),'REC startup script only',flush=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        FIX['KIT']['simulate'](Path(tmp),target,previous_pair=(prior,T['NOW'],T['OLD']))
    env=SERVICE['replay'].__globals__
    env.update(API=T,old=T['NOW'],new=T['NEXT'])
    env['FIX']['OLD']=prior
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        SERVICE['replay'](Path(tmp),target,isolated=T['BASE']['NOW'])


if __name__=='__main__':
    if not __debug__ or len(sys.argv)!=3:
        raise SystemExit('test_rec_wifi_bsd_transition.py old-candidate new-candidate (assertions required)')
    check(*(Path(p).resolve(strict=True) for p in sys.argv[1:]))
