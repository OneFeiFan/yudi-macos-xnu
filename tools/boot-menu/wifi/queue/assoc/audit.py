# SPDX-License-Identifier: MIT
"""Verify the fallback call and idempotent path on the paired 26B123 inputs."""
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent


def verify(kc,linked):
    return runpy.run_path(str(HERE.parent/'logger/audit.py'))['verify'](kc,linked)


def check(kc,stock):
    import capstone as cs
    md=cs.Cs(cs.CS_ARCH_ARM64,cs.CS_MODE_ARM)
    def require(ok,msg):
        if not ok: raise ValueError(msg)
    def read(image,group):
        return {s:v for s,k,_,_,v in image.symbols(image.macho(group)) if v and k & 14==14}
    def code(image, names, name, n):
        a=names[name]
        p=image.file_offset(a)
        ops=list(md.disasm(image.data[p:p+4*n],a))
        require(len(ops)==n,'short '+name)
        return ops
    def op(ops,i,text):
        require(ops[i].mnemonic+' '+ops[i].op_str==text,'changed SET_POWER ABI at '+str(i))
    def target(ops,i,m):
        require(ops[i].mnemonic==m,'changed branch')
        return int(ops[i].op_str.split('#')[-1],16)
    names=read(kc,'com.apple.iokit.IO80211Family')
    entry='__ZL8setPOWERP17IO80211ControllerP23IO80211SkywalkInterfaceP20IO80211APIUserClientP13apple80211req'
    call='__Z18apple80211setPOWERP23IO80211SkywalkInterfaceP21apple80211_power_data'
    send=code(kc,names,entry,49)
    direct=code(kc,names,call,59)
    op(send,7,'cmp w8, #0x18')
    op(send,17,'mov w4, #0x18')
    require(target(send,25,'bl')==names[call] and target(send,26,'cbnz')==send[42].address,
            'changed fallback or notification')
    op(send,31,'mov x17, #0xb70')
    op(send,35,'mov w1, #1')
    op(send,40,'blraa x8, x16')
    op(direct,40,'mov x17, #0xd10')
    op(direct,45,'mov x1, x20')
    op(direct,46,'mov x2, x19')
    vendor=read(stock,'com.apple.driver.AppleBCMWLANCore')
    impl=code(stock,vendor,'__ZN16AppleBCMWLANCore8setPOWEREP23IO80211SkywalkInterfaceP21apple80211_power_data',130)
    op(impl,8,'mov x20, x2')
    op(impl,126,'ldr w9, [x20, #8]')
    op(impl,127,'cmp w8, w9')
    require(target(impl,128,'b.ne')>impl[129].address,'unexpected state change')
    op(impl,129,'mov w20, #0')
    return dict(request=24,controller_slot=418,notification_slot=366,event=1,
                change_supported=False,runtime_checked=False)
