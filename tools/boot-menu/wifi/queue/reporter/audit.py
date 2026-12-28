# SPDX-License-Identifier: MIT
"""Audit the reporter base and all authenticated slots against the actual fileset."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
QUEUE = runpy.run_path(str(HERE.parent/'audit.py'))


def verify(kc):
    report = QUEUE['verify'](kc)
    image = kc.macho('org.xnulinux.driver.XnuEthernet')
    const, = [s for g in image['segments'] if g['name']=='__DATA_CONST'
              for s in g['sections'] if s['name']=='__const']
    executable, = [g for g in image['segments'] if g['name']=='__TEXT_EXEC']
    local = range(const['va'], const['va']+const['size'], 8)
    code = range(executable['va'], executable['va']+executable['filesize'])
    names = {s:v for name in ('com.apple.iokit.IO80211Family','com.apple.kernel')
             for s,k,_,_,v in kc.symbols(kc.macho(name)) if v and k & 14 == 14}
    supers = {names['__ZN19CommonFaultReporter10superClassE']:names['__ZN8OSObject10gMetaClassE'],
              names['__ZN16IO80211WorkQueue10superClassE']:names['__ZN10IOWorkLoop10gMetaClassE']}
    roots = [names['__ZTV'+n]+16 for n in ('19CommonFaultReporter','20IO80211FaultReporter')]
    wanted = {p+i*8 for p in roots for i in range(42)}
    table = {s:(t,a,d,v,k) for s,_,t,a,d,v,k in kc.chained_sites()
             if s in local or s in supers or s in wanted}
    if any(table[s][0]!=v for s,v in supers.items()):
        raise ValueError('unexpected superclass')
    common,real = [[table[p+i*8] for i in range(42)] for p in roots]
    if any(x[1:]!=y[1:] for x,y in zip(common,real)):
        raise ValueError('stock reporter ABI differs')
    api = ('12triggerFaultEjPKcjS1_iS1_',
           '17registerCallbacksEPN15CCFaultReporter19register_callback_tEjP8OSObjectPKc',
           '19unregisterCallbacksEP8OSObject')
    if [r[0] for r in real[39:]]!=[names['__ZN20IO80211FaultReporter'+s] for s in api]:
        raise ValueError('stock callback ABI differs')
    found = []
    for site, row in table.items():
        if site not in local or row!=common[12]: continue
        start = site-12*8
        if start not in local or start+41*8 not in local: continue
        rows = [table.get(start+i*8) for i in range(42)]
        if None in rows: continue
        if [i for i,r in enumerate(rows) if r[0] in code]!=[0,1,7,39,40,41]: continue
        # Same SDK reserved Dispatch implementation as the network controller.
        if any(x[0] not in code and x[0]!=y[0] and i!=16
               for i,(x,y) in enumerate(zip(rows,common))): continue
        found.append([i for i,(x,y) in enumerate(zip(rows,common)) if x[1:]!=y[1:]])
    if found!=[[]]:
        raise ValueError('missing or incompatible reporter '+str(found))
    report['CommonFaultReporter'] = dict(slots=42,mismatches=[],overrides=[39,40,41])
    return report
