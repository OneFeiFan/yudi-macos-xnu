#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check 26B123 station prerequisites and the one-object delta offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy

WIFI = Path(__file__).resolve().parents[1]/'tools/boot-menu/wifi'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def inspect(kernel, reporter, guest):
    import capstone as cs
    prior = json.loads((reporter/'reporter.json').read_bytes())
    data = json.loads((guest/'publish.json').read_bytes())
    raw = (guest/'kc.bin').read_bytes()
    inputs = runpy.run_path(str(WIFI/'queue/publish/link.py'))['inputs']
    require(sha256((reporter/'reporter.json').read_bytes()).hexdigest()==
            '096a0eb5180b2033cb090e013ecfdba2c269f8826f7be4712a4b730e6c525894' and
            sha256((reporter/'kc.bin').read_bytes()).hexdigest()==prior['kc'], 'unpaired reporter')
    require(data['schema']=='rec-queue-publish-v1' and data['inputs']==inputs() and
            data['kc']==sha256(raw).hexdigest() and data['reporter']==prior['kc'], 'unpaired initial publication')
    require(data.keys()-prior.keys()=={'reporter'} and
            {k for k in prior if prior[k]!=data.get(k)}=={'schema','inputs','objects','station','kc'} and
            data['objects'].keys()==prior['objects'].keys() and
            {k for k in prior['objects'] if prior['objects'][k]!=data['objects'][k]}=={'station-probe.o'} and
            data['station']==data['objects']['station-probe.o'], 'unexpected station change')
    kc = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](raw)
    names = {s:v for group in ('com.apple.iokit.IO80211Family','com.apple.kernel')
             for s,k,_,_,v in kc.symbols(kc.macho(group)) if v and k & 14 == 14}
    dis = cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)
    sky = '__ZN23IO80211SkywalkInterface'
    infra = '__ZN21IO80211InfraInterface'
    start = '5startEP9IOService'
    init = '4initEv'

    def code(symbol, words):
        address = names[symbol] if isinstance(symbol,str) else symbol
        pos = kc.file_offset(address)
        ops = list(dis.disasm(kc.data[pos:pos+words*4],address))
        require(len(ops)==words,'truncated body')
        return ops

    def op(ops, i, text):
        ins = ops[i]
        require(f'{ins.mnemonic} {ins.op_str}'==text, f'changed instruction at {i}: {text}')

    def imm(ops, i, mnemonic):
        require(ops[i].mnemonic==mnemonic,'changed call or condition')
        return int(ops[i].op_str.rsplit('#',1)[1],16)

    def imported(ops, i):
        stub = code(imm(ops,i,'bl'),4)
        op(stub,2,'ldr x16, [x17]')
        op(stub,3,'braa x16, x17')
        return imm(stub,0,'adrp')+imm(stub,1,'add')

    base = names['__ZTV23IO80211SkywalkInterface']
    setup = code(infra+init,23)
    require(imm(setup,6,'adrp')+imm(setup,7,'add')==base,'changed initial super')
    op(setup,8,'ldr x9, [x8, #0xb8]!')
    op(setup,19,'str x8, [x19, #0x128]')
    mac = code(sky+'4initEP9IOServiceP10ether_addr',48)
    op(mac,15,'ldr x8, [x20, #0x120]')
    require(imm(mac,16,'cbnz')==mac[27].address and
            imm(mac,28,'bl')==names[sky+'9initIvarsEv'], 'different MAC init')
    ivars = code(sky+'9initIvarsEv',35)
    op(ivars,21,'mov w1, #0xf0')
    op(ivars,22,'mov w2, #0')
    op(ivars,23,'mov w3, #0xf0')
    op(mac,34,'strh w10, [x8, #0xe8]')
    op(mac,35,'str w9, [x8, #0xe4]')
    op(code(sky+'16setInterfaceRoleEj',9),8,'str w1, [x9, #0x58]')
    op(code(sky+'14setInterfaceIdEj',3),2,'str w1, [x8, #0x5c]')
    attach = code('__ZN17IO80211Controller15attachInterfaceEP8OSObjectP9IOService',43)
    op(attach,28,'ldr w9, [x9, #0x58]')
    op(attach,29,'cmp w9, #1')
    op(attach,31,'str x20, [x8, #0x188]')
    op(attach,38,'cset w0, ne')
    family = code(infra+start,277)
    require(imm(family,13,'adrp')+imm(family,14,'add')==base,'different start parent')
    op(family,16,'ldr x8, [x8, #0x600]')
    radio = code(sky+start,76)
    op(radio,62,'ldr x9, [x16, #0xc98]')
    op(radio,67,'str x0, [x8, #0x38]')
    op(radio,73,'ldr x8, [x16, #0x20]!')
    timer = names['__ZN18IO80211TimerSource15allocWithParamsE26IO80211TimerSourcePriorityP8OSObjectP16IO80211WorkQueuePFvS2_PS_E']
    for queue, factory in [(168,176),(190,198),(203,211)]:
        op(family,queue,'ldr x2, [x8, #0x38]')
        require(imm(family,factory,'bl')==timer,'different timer constructor')
    require(imm(family,166,'cbz')==family[180].address and
            imm(family,179,'cbz')==family[266].address, 'different conditional debounce timer')
    targets = {base+0xb8:names[sky+init],base+0x600:names[sky+start],
               imported(ivars,24):names['_memset_s'],imported(family,276):names['_panic']}
    require({s:t for s,_,t,*_ in kc.chained_sites() if s in targets}==targets,
            'different family/OS dependencies')
    return dict(kc=data['kc'],changed=['station-probe.o'],skywalk_reset_before_mac=240,
                role=1,queue=403,station_timer_calls=3,conditional_debounce_alloc_failure='_panic',
                runtime_checked=False)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','reporter','guest'):
        cli.add_argument(name,type=Path)
    print(json.dumps(inspect(**vars(cli.parse_args())),sort_keys=True))
