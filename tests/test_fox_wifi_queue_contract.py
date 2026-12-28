#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only checks of the 26B123 workloop and fault reporter contracts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parents[1]/'tools/boot-menu/wifi/queue'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def contract(kernel, guest):
    import capstone as cs
    receipt = json.loads((guest/'reporter.json').read_bytes())
    raw = (guest/'kc.bin').read_bytes()
    require(receipt['schema']=='rec-queue-reporter-v1' and receipt['kc']==sha256(raw).hexdigest(),
            'expected queue+reporter KC')
    require(receipt['inputs']==runpy.run_path(str(HERE/'reporter/link.py'))['inputs'](),
            'different source projection')
    kc = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](raw)
    names = {s:v for name in ('com.apple.iokit.IO80211Family','com.apple.kernel')
             for s,k,_,_,v in kc.symbols(kc.macho(name)) if v and k & 14 == 14}
    family = '__ZN17IO80211Controller'
    queue = '__ZN16IO80211WorkQueue'
    dis = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)

    def code(address, words):
        addr = names[address] if isinstance(address,str) else address
        offset = kc.file_offset(addr)
        result = list(dis.disasm(kc.data[offset:offset+4*words],addr))
        require(len(result)==words, 'short function')
        return result

    def check(items, pos, phrase):
        op = items[pos]
        require((op.mnemonic+' '+op.op_str).strip()==phrase, f'changed operation {pos}: {phrase}')

    def branch(items, pos, op):
        i = items[pos]
        require(i.mnemonic==op, f'changed branch {pos}')
        return int(i.op_str.split('#')[-1],16)

    def address(items, pos):
        require(items[pos].mnemonic=='adrp', 'unknown page')
        return int(items[pos].op_str.split('#')[-1],16)

    check(code(family+'14createWorkLoopEv',6),5,'mov x17, #0xc88')
    check(code('__ZNK17IO80211Controller11getWorkLoopEv',6),5,'mov x17, #0xc98')
    check(code(family+'15createWorkQueueEv',2),1,'mov w0, #0')
    check(code('__ZNK17IO80211Controller12getWorkQueueEv',2),1,'mov x0, #0')
    factory = code(queue+'9workQueueEv',50)
    getter = code(queue+'19getDefaultWorkQueueEv',4)
    setter = code(queue+'19setDefaultWorkQueueEPS_',4)
    require(address(factory,32)==address(getter,1)==address(setter,1), 'different default slot')
    check(getter,2,'ldr x0, [x8, #0xd00]')
    check(setter,2,'str x0, [x8, #0xd00]')
    check(factory,27,'ldr x8, [x16, #0xa8]!')
    require(branch(factory,31,'cbz')==factory[37].address, 'changed init failure')
    check(factory,33,'ldr x9, [x8, #0xd00]')
    require(branch(factory,34,'cbnz')==factory[46].address, 'replaces prior queue')
    check(factory,35,'str x19, [x8, #0xd00]')
    check(factory,41,'ldr x8, [x16, #0x28]!')
    check(factory,45,'mov x19, #0')

    check(code('__ZN19CommonFaultReporter9MetaClassC1Ev',9),8,'mov w3, #0x10')
    start = code(family+'5startEP9IOService',194)
    name = family+'28findAndAttachToFaultReporterEv'
    require(branch(start,192,'bl')==names[name], 'changed attach path')
    find = code(name,91)
    check(find,16,'mov x17, #0xdb0')
    check(find,21,'blraa x8, x16')
    check(find,31,'str x21, [x8, #0x58]')
    check(find,36,'ldr x8, [x16, #0x20]!')
    check(find,39,'blraa x8, x16')
    check(find,62,'ldr x8, [x8, #0x58]')
    check(find,79,'ldr x8, [x8, #0x58]')
    for i,j in ((22,55),(63,74),(80,84)):
        require(branch(find,i,'cbz')==find[j].address, f'changed null check {i}')
    stub = code(branch(find,90,'bl'),4)
    check(stub,1,'add x17, x17, #0x868')
    check(stub,2,'ldr x16, [x17]')
    check(stub,3,'braa x16, x17')
    panic_site = address(stub,0)+0x868
    check(code(family+'22getCommonFaultReporterEv',3),2,'ldr x0, [x8, #0x58]')
    stop = code(family+'4stopEP9IOService',157)
    check(stop,146,'ldr x0, [x8, #0x58]')
    check(stop,152,'ldr x8, [x16, #0x28]!')
    check(stop,154,'blraa x8, x16')
    check(stop,156,'str xzr, [x8, #0x58]')

    # Independent verification of the driver's reserved SDK slot. Do
    # not whitelist a generic replacement target based on its slot ID.
    net = kc.macho('org.xnulinux.driver.XnuEthernet')
    const, = [s for g in net['segments'] if g['name']=='__DATA_CONST'
              for s in g['sections'] if s['name']=='__const']
    exe, = [g for g in net['segments'] if g['name']=='__TEXT_EXEC']
    local = range(const['va'],const['va']+const['size'],8)
    text = range(exe['va'],exe['va']+exe['filesize'])
    base = names['__ZTV19CommonFaultReporter']+16
    targets = {s:t for s,_,t,*_ in kc.chained_sites()
               if s in local or s in (panic_site,base+16*8)}
    require(targets[panic_site]==names['_panic'], 'different null dependency')
    found = [s-12*8 for s,t in targets.items() if s in local
             and t==names['__ZN8OSObject8DispatchE5IORPC']
             and all(targets.get(s+(n-12)*8) in text for n in (0,1,7,39,40,41))]
    require(len(found)==1, 'nonunique reporter vtable')
    require(targets[base+16*8]==names['__ZN15OSMetaClassBase8DispatchE5IORPC']
            and targets[found[0]+16*8]==names['__ZN15OSMetaClassBase25_RESERVEDOSMetaClassBase3Ev'],
            'unexpected SDK reserved method')
    return dict(kc=receipt['kc'],workloop=[401,403],factory_init=21,default_if_empty=True,
                release_on_factory_failure=5,reporter=438,no_prior_and_null='_panic',
                reporter_size=16,reporter_retain=4,stop_release=5,sdk_reserved=16,
                runtime_checked=False)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kernel',type=Path)
    cli.add_argument('guest',type=Path)
    args = cli.parse_args()
    print(json.dumps(contract(args.kernel,args.guest),sort_keys=True))
