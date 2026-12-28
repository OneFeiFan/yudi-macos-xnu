# SPDX-License-Identifier: MIT
"""Compare the emitted arm64e ABI with the family in the same fileset."""
import argparse
from pathlib import Path
import runpy


def inspect(kc):
    network = kc.macho('org.xnulinux.driver.XnuEthernet')
    const, = [s for g in network['segments'] if g['name']=='__DATA_CONST'
              for s in g['sections'] if s['name']=='__const']
    executable, = [g for g in network['segments'] if g['name']=='__TEXT_EXEC']
    local = range(const['va'], const['va']+const['size'], 8)
    code = range(executable['va'], executable['va']+executable['filesize'])
    family = kc.macho('com.apple.iokit.IO80211Family')
    names = {s:v for s,k,_,_,v in kc.symbols(family) if v and k & 14 == 14}
    specs = {'IO80211Controller': (471,19), 'IO80211InfraProtocol': (684,213)}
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
            if foreign == [16] and len(native)==changes:
                candidates.append(rows)
        if len(candidates)!=1:
            raise ValueError('ambiguous or changed network vtable '+name)
        rows, = candidates
        bad = [i for i,r in enumerate(rows) if r[1:]!=stock[i][1:] or not r[1]]
        results[name] = dict(slots=count, mismatches=bad)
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
