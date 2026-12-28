# SPDX-License-Identifier: MIT
"""Reject a changed Apple80211 request size, payload offset or version convention."""
def check(parser, stock, linked):
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def match(image, bundle, token, expected):
        hits = [v for n,k,_,_,v in image.symbols(image.macho(bundle))
                if token in n and n.endswith(token) and v and k & 14 == 14]
        if len(hits) != 1:
            raise ValueError('unrecognized CARD_CAPABILITIES method '+token)
        base, size = hits[0], max(expected)+4
        pos = image.file_offset(base,size)
        body = {pc-base:op+' '+args for pc,_,op,args in md.disasm_lite(image.data[pos:pos+size],base)}
        if any(body.get(at)!=op for at,op in expected.items()):
            raise ValueError('review CARD_CAPABILITIES record layout')
    original = parser(stock.read_bytes())
    for image in (original, linked):
        match(image,'com.apple.iokit.IO80211Family',
              'getCARD_CAPABILITIESP17IO80211ControllerP23IO80211SkywalkInterfaceP20IO80211APIUserClientP13apple80211req',
              {0x6c:'mov w2, #0xc',0x70:'mov w4, #0x1c',0xa8:'cmp w9, #0x17',
               0xac:'mov w10, #0x17',0xbc:'add x1, x8, #4'})
    match(original,'com.apple.driver.AppleBCMWLANCore',
          'getCARD_CAPABILITIESEP23IO80211SkywalkInterfaceP26apple80211_capability_data',
          {0x34:'stur xzr, [x2, #0x14]',0x38:'mov w8, #1',0x3c:'str w8, [x2]'})
