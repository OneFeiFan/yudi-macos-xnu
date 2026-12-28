# SPDX-License-Identifier: MIT
"""Verify buffer sizes, selectors and protocol slots on the real 26B123 pair."""
from pathlib import Path
import runpy


def check(parser, stock, linked):
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    previous = runpy.run_path(str(Path(__file__).resolve().parent.parent/'card/audit.py'))
    previous['check'](parser, stock, linked)
    original = parser(stock.read_bytes())
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def match(image, lib, prefix, expected):
        hits = [v for n,k,_,_,v in image.symbols(image.macho(lib))
                if n.startswith(prefix) and v and k & 14 == 14]
        if len(hits) != 1:
            raise ValueError('unexpected channel method '+prefix)
        base, size = hits[0], max(expected)+4
        off = image.file_offset(base, size)
        body = {pc-base:op+' '+args for pc,_,op,args in md.disasm_lite(image.data[off:off+size],base)}
        if any(body.get(at) != op for at,op in expected.items()):
            raise ValueError('changed channel ABI '+prefix)

    lib = 'com.apple.iokit.IO80211Family'
    for image in (original, linked):
        match(image, lib, '__ZL10getOP_MODEP17IO80211Controller',
              {0x58:'mov w2, #0xf', 0x5c:'mov w4, #8', 0x84:'ldr w8, [sp, #4]'})
        match(image, lib, '__ZL21getSUPPORTED_CHANNELSP17IO80211Controller',
              {0x20:'mov w9, #0x12d8', 0x40:'mov w2, #0x1b', 0x48:'mov w4, #0x12d8'})
        match(image, lib, '__Z20apple80211getOP_MODEP23', {0x80:'mov x17, #0xf40'})
        match(image, lib, '__Z31apple80211getSUPPORTED_CHANNELSP23', {0x78:'mov x17, #0xf50'})
    match(original, 'com.apple.driver.AppleBCMWLANCore',
          '__ZN16AppleBCMWLANCore21getSUPPORTED_CHANNELSEP27',
          {0x3c:'ldr w8, [x1, #0x12c8]', 0x44:'ldr w8, [x19, #0x12cc]',
           0x198:'ldr w14, [x19, #4]'})
