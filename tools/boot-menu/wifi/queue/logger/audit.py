# SPDX-License-Identifier: MIT
"""Check the paired 26B123 CoreCapture contract. Read only, no runtime calls."""
import struct


def verify(kc,linked):
    import capstone as cs
    md = cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)
    family='com.apple.iokit.IO80211Family'
    capture='com.apple.driver.corecapture'
    members = {s:v for group in (family,capture)
               for s,k,_,_,v in kc.symbols(kc.macho(group)) if v and k & 14 == 14}
    pipe='__ZN6CCPipe21withOwnerNameCapacityEP9IOServicePKcS3_PK13CCPipeOptions'
    log='__ZN11CCLogStream15withPipeAndNameEP6CCPipePKcPK15CCStreamOptions'
    generic='__ZN8CCStream15withPipeAndNameEP6CCPipePKcPK15CCStreamOptions'
    ctl='__ZN17IO80211Controller'
    begin='__ZN6CCPipe9startPipeEv'
    stop='__ZN6CCPipe8stopPipeEv'
    get=ctl+'15getGlobalLoggerEv'
    put=ctl+'15setGlobalLoggerEP11CCLogStream'
    expected = {members[n] for n in (pipe,log,begin,stop,get,put)}

    def require(ok,msg):
        if not ok: raise ValueError(msg)

    def code(name, size):
        address=members[name] if isinstance(name,str) else name
        f=kc.file_offset(address)
        result=list(md.disasm(kc.data[f:f+4*size],address))
        require(len(result)==size,'truncated '+str(name))
        return result

    def check(ops, i, expected):
        item=ops[i]
        require(item.mnemonic+' '+item.op_str==expected,
                f'26B123 instruction {i} changed, expected {expected}')

    def addr(ops, i, mnemonic):
        require(ops[i].mnemonic==mnemonic, 'changed branch or address')
        return int(ops[i].op_str.rsplit('#',1)[1],16)

    def imported(ops, i):
        call=code(addr(ops,i,'bl'),4)
        check(call,2,'ldr x16, [x17]')
        check(call,3,'braa x16, x17')
        return addr(call,0,'adrp')+addr(call,1,'add')

    # monitor rejects a null CCLogStream before setupControlPathLogging.
    mon=code('__ZN24IO80211ControllerMonitor29initWithControllerAndProviderEP17IO80211ControllerP9IOService',78)
    check(mon,20,'mov x17, #0xd70')
    check(mon,25,'blraa x8, x16')
    check(mon,27,'str x0, [x8, #0xe30]')
    require(addr(mon,28,'cbz')==mon[45].address and addr(mon,48,'b')==mon[58].address,
            'different monitor error path')
    check(mon,58,'mov w0, #0')
    start=code(ctl+'5startEP9IOService',193)
    check(start,128,'ldr x9, [x16, #0xd70]')
    check(start,134,'str x0, [x8, #0x710]')
    require(addr(start,137,'bl')==members[ctl+'17createIOReportersEP9IOService'] and
            addr(start,186,'bl')==members[ctl+'23setupControlPathLoggingEv'],
            'changed logging order')
    check(start,184,'strb w9, [x8, #0x4d0]')
    getter,setter = code(get,4),code(put,5)
    check(getter,2,'ldr x0, [x8, #0x710]')
    check(setter,2,'str x0, [x8, #0x710]')
    require(addr(getter,1,'adrp')==addr(setter,1,'adrp')==addr(start,133,'adrp'),
            'different global logger')
    # Compare option shapes with the stock, non-debug setup. Call factories,
    # never invoke this private setup out of order.
    opts=code(ctl+'15setupLQMLoggingEv',117)
    for i,op in {
        27:'mov w0, #0x350',32:'ldr q0, [x8, #0xc0]',34:'ldr q1, [x8, #0xd0]',
        35:'stp q0, q1, [x20]',36:'mov w8, #0x3e8',37:'str w8, [x20, #0x20]',
        40:'add x0, x20, #0x124',44:'add x0, x20, #0x24',50:'add x0, x20, #0x244',
        54:'add x8, x20, #0x224',55:'mov x9, #0x400000',56:'movk x9, #2, lsl #32',
        57:'str x9, [x8]',67:'mov w0, #0x358',71:'str wzr, [x22]',
        72:'movi v0.2d, #0xffffffffffffffff',73:'str d0, [x22, #8]',
        78:'add x0, x22, #0x58',110:'ldr x9, [x16, #0x898]'}.items():
        check(opts,i,op)
    page=addr(opts,31,'adrp')
    require(page==addr(opts,33,'adrp') and
            struct.unpack_from('<8I',kc.data,kc.file_offset(page+0xc0))==
            (0,0,1,0,0x20000,0,0x10000,0), 'changed logging attributes')
    dispatch=code(generic,65)
    require(addr(dispatch,35,'cbz')==dispatch[60].address and addr(dispatch,63,'bl')==members[log],
            'stream type zero is not CCLogStream')
    check(dispatch,32,'ldr w8, [x19]')
    factory=code(pipe,36)
    check(factory,20,'ldr w8, [x19]')
    require(addr(factory,21,'cbz')==factory[30].address and
            addr(factory,34,'bl')==members['__ZN9CCLogPipe21withOwnerNameCapacityEP9IOServicePKcS3_PK13CCPipeOptions'],
            'pipe type zero is not CCLogPipe')
    base=members['__ZTV9CCLogPipe']+16
    contract={imported(opts,63):members[pipe],imported(opts,92):members[generic],
              base+8*275:members[begin],base+8*276:members[stop],
              members['__ZN11CCLogStream10superClassE']:members['__ZN8CCStream10gMetaClassE']}
    found={}
    calls=set()
    segments=kc.macho('org.xnulinux.driver.XnuEthernet')['segments']
    for site,_,target,*_ in kc.chained_sites():
        if site in contract: found[site]=target
        if target in expected and any(g['va']<=site<g['va']+g['filesize'] for g in segments):
            calls.add(target)
    require(found==contract,'unmatched concrete CoreCapture types')
    for s in (s for g in segments if g['name']=='__TEXT_EXEC'
              for s in g['sections'] if s['name']=='__text'):
        for delta in range(0,s['size']-3,4):
            word,=struct.unpack_from('<I',kc.data,s['fileoff']+delta)
            if word & 0x7c000000 != 0x14000000: continue
            target=s['va']+delta+4*(((word&0x03ffffff)^0x02000000)-0x02000000)
            if target in expected: calls.add(target)
    require(calls==(expected if linked else set()),'unexpected logger linkage '+str(
            [n for n,v in members.items() if v in expected-calls]))
    return dict(logger_slot=430,monitor_requires_logger=True,pipe_bytes=848,
                stream_bytes=856,capacity=4194304,imports=len(calls),runtime_checked=False)
