# SPDX-License-Identifier: MIT
"""Compare the emitted arm64e ABI with the family in the same fileset."""
import argparse
from pathlib import Path
import runpy
import struct


def inspect(kc):
    network = kc.macho('org.xnulinux.driver.XnuEthernet')
    const, = [s for g in network['segments'] if g['name']=='__DATA_CONST'
              for s in g['sections'] if s['name']=='__const']
    executable, = [g for g in network['segments'] if g['name']=='__TEXT_EXEC']
    local = range(const['va'], const['va']+const['size'], 8)
    code = range(executable['va'], executable['va']+executable['filesize'])
    family = kc.macho('com.apple.iokit.IO80211Family')
    names = {s:v for s,k,_,_,v in kc.symbols(family) if v and k & 14 == 14}
    specs = {'IO80211Controller': (471,21), 'IO80211InfraProtocol': (684,213)}
    starts = {s:names['__ZTV'+str(len(s))+s]+16 for s in specs}
    wanted = {starts[s]+8*i for s,(n,_) in specs.items() for i in range(n)}
    table = {site:(target,auth,div,addr,key)
             for site,_,target,auth,div,addr,key in kc.chained_sites()
             if site in local or site in wanted}
    results = {}
    for name,(count,changes) in specs.items():
        stock = [table[starts[name]+8*i] for i in range(count)]
        # The local kext has no exported class names. Identify the unique table
        # by IOService::Dispatch and the full set of inherited implementations.
        candidates = []
        for site, entry in table.items():
            if site not in local or entry != stock[12]:
                continue
            origin = site-12*8
            if origin not in local or origin+(count-1)*8 not in local:
                continue
            rows = [table.get(origin+i*8) for i in range(count)]
            if None in rows:
                continue
            native = [i for i,r in enumerate(rows) if r[0] in code]
            foreign = [i for i,r in enumerate(rows) if r[0]!=stock[i][0] and r[0] not in code]
            # The existing route check verifies the two specific SDK reserved
            # symbols at slot 16. Its authentication contract must still agree.
            expected = [0,1,7,22,190,191,362,400,401,403,409,414,415,416,417,418,419,420,421,430,438]
            if name=='IO80211Controller' and native!=expected:
                continue
            if foreign == [16] and len(native)==changes:
                candidates.append(rows)
        if len(candidates)!=1:
            raise ValueError('ambiguous or changed network vtable '+name)
        rows, = candidates
        bad = [i for i,r in enumerate(rows) if r[1:]!=stock[i][1:] or not r[1]]
        results[name] = dict(slots=count, mismatches=bad)
    # WorkQueue's exported factory returns an IOWorkLoop subclass. Only
    # borrow its normal OSObject retain/release and inherited init/free.
    def symbols(bundle):
        return {n:v for n,k,_,_,v in kc.symbols(kc.macho(bundle)) if v and k & 14 == 14}
    qtable = names['__ZTV16IO80211WorkQueue']+16
    loop = symbols('com.apple.kernel')['__ZTV10IOWorkLoop']+16
    inherited = {4,5,21,22,44,45}
    references = {v+8*i for v in (qtable,loop) for i in inherited}
    imports = {names[name] for name in (
        '__ZN16IO80211WorkQueue9workQueueEv',
        '__ZN16IO80211WorkQueue19getDefaultWorkQueueEv',
        '__ZN16IO80211WorkQueue19setDefaultWorkQueueEPS_')}
    sites, linked = {},set()
    for site,_,target,auth,div,addr,key in kc.chained_sites():
        if site in references: sites[site]=(target,auth,div,addr,key)
        if target in imports and any(seg['va']<=site<seg['va']+seg['filesize'] for seg in network['segments']):
            linked.add(target)
    if any(sites[qtable+8*i]!=sites[loop+8*i] for i in inherited):
        raise ValueError('unexpected IOWorkLoop ABI')
    # The fileset linker resolves external arm64 BRANCH26 relocations
    # directly when in range. Those calls have no chained data site.
    for section in executable['sections']:
        if section['name']!='__text': continue
        for delta in range(0,section['size']-3,4):
            word, = struct.unpack_from('<I',kc.data,section['fileoff']+delta)
            if word & 0x7c000000 != 0x14000000: continue
            distance=((word & 0x03ffffff) ^ 0x02000000)-0x02000000
            target=section['va']+delta+4*distance
            if target in imports: linked.add(target)
    if linked!=imports: raise ValueError('unresolved work queue imports: '+str(
        sorted(k for k,v in names.items() if v in imports-linked)))
    results['IO80211WorkQueue']=dict(slots=len(inherited),mismatches=[],imports=len(linked))
    return results


def verify(kc):
    report = inspect(kc)
    if any(r['mismatches'] for r in report.values()):
        raise ValueError('wireless family ABI mismatch: '+str(report))
    return report


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kernel', type=Path)
    cli.add_argument('kc', type=Path)
    args = cli.parse_args()
    parser = runpy.run_path(str(args.kernel/'scripts/fileset_kc.py'))['Kernelcache']
    result = inspect(parser(args.kc.read_bytes()))
    for cls, check in result.items():
        bad = check['mismatches']
        print(cls, 'slots', check['slots'], 'mismatches', len(bad), 'first', bad[:6])
    raise SystemExit(int(any(row['mismatches'] for row in result.values())))
