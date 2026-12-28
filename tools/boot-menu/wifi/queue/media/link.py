#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the registration ABI and reuse the previous station-only KC builder."""
from pathlib import Path
import argparse
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'bsd/link.py'))
need, sha = BASE['need'], BASE['sha']
previous_inputs = BASE['inputs']


def inputs():
    return {**previous_inputs(), **{'media/'+name:sha(HERE/name)
                                    for name in ('link.py', 'stage.py', 'medium.inc')}}


def check(kernel, stock):
    import capstone
    raw = stock.read_bytes()
    image = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](raw)
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64,capstone.CS_MODE_ARM)
    def match(lib, function, expected):
        group = image.macho('com.apple.iokit.' + lib)
        hits = [v for name,k,_,_,v in image.symbols(group) if function in name and v and k&14==14]
        need(len(hits)==1,'unexpected registration method '+function)
        size = max(expected)+4
        pos = image.file_offset(hits[0],size)
        code = {pc-hits[0]:op+' '+args for pc,_,op,args in decoder.disasm_lite(raw[pos:pos+size],hits[0])}
        need(all(code.get(at)==ins for at,ins in expected.items()),'registration ABI changed '+function)
    match('IOSkywalkFamily','IOSkywalkNetworkInterface21getInterfaceSubFamilyE',{20:'ldr w0, [x8, #0xc]'})
    match('IOSkywalkFamily','IOSkywalkNetworkInterface18getInterfaceFamilyE',{20:'ldr w0, [x8, #8]'})
    match('IOSkywalkFamily','IOSkywalkEthernetInterface20initRegistrationInfoE',
          {0xbc:'mov w8, #2',0xc8:'str w8, [x23]',0xe4:'mov w8, #0x22',0xe8:'str w0, [x19, #0xc]',
           0xec:'str w8, [x19, #0x24]',0x108:'mov w8, #0x20',0x114:'str w8, [x19, #0x28]'})
    match('IO80211Family','IO80211SkywalkInterface13getMediumTypeE',{4:'mov w0, #0x80'})


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','previous','output'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked output')
    check(args.kit/'kernel',args.stock)
    # Keep the deployed recipe and all of its input digests reproducible.
    from types import FunctionType
    link=BASE['link']
    build=FunctionType(link.__code__,dict(link.__globals__,HERE=HERE,inputs=inputs))
    build(**{k:v.resolve() for k,v in vars(args).items()})
