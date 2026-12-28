# SPDX-License-Identifier: MIT
"""Check 26B123's single-link callback, address array base and primary copy."""
from pathlib import Path
import runpy


def check(parser, stock, linked):
    import capstone as cs
    base = Path(__file__).resolve().parent.parent
    runpy.run_path(str(base/'channels/audit.py'))['check'](parser,stock,linked)
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    for image in (parser(stock.read_bytes()), linked):
        family = image.macho('com.apple.iokit.IO80211Family')
        addr, = [v for n,k,_,_,v in image.symbols(family) if k & 14 == 14 and v
                 and n == '__ZN22IO80211MacAddressAgent13setMacAddressER10ether_addrjb']
        off = image.file_offset(addr,0x288)
        seen = {pc-addr:(ins+' '+args) for pc,_,ins,args in
                md.disasm_lite(image.data[off:off+0x288],addr)}
        for at,op in {0x148:'ldr w9, [sp, #0x50]', 0x14c:'str w9, [sp, #0x6c]',
                      0x150:'ldrh w9, [sp, #0x54]', 0x154:'strh w9, [sp, #0x70]',
                      0x26c:'mov x17, #0xf18', 0x278:'add x1, sp, #0x6c',
                      0x284:'blraa x8, x16'}.items():
            if seen.get(at)!=op:
                raise ValueError('address layout changed at '+hex(at))
    if b'YudiWifi: en2 address mode=' not in linked.data:
        raise ValueError('missing en2 address handler')
