#!/usr/bin/env python3
"""Check yudi's 26B123 Wi-Fi wire contracts against the owner-supplied arm64e KC.

Read-only. No vendor code is linked, patched, or exported. These checks cover
layout and dispatch. They do not prove the event semantics or service lifecycle.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess

import capstone


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def inspect(kernel, stock):
    data = stock.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    require(digest == json.loads((kernel/'kernel.json').read_text())['stock_sha256'], 'stock KC mismatch')
    kc = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache'](data)
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    books = {}
    for bundle in ('com.apple.iokit.IO80211Family', 'com.apple.driver.AppleBCMWLANCore'):
        pairs = [(v, n[1:]) for n, t, _, _, v in kc.symbols(kc.macho(bundle))
                 if t & 14 == 14 and v and n.startswith('__Z') and 'os_log_fmt' not in n]
        names = subprocess.check_output(['c++filt'], input='\n'.join(n for _, n in pairs),
                                        text=True).splitlines()
        require(len(names) == len(pairs), 'demangler output truncated')
        books[bundle] = {v: n for (v, _), n in zip(pairs, names)}

    def check(name, *facts):
        # Restrict checks to one known method and its reviewed field accesses.
        hits = [(table, va) for table in books.values() for va, label in table.items()
                if label.startswith(name+'(')]
        require(len(hits) == 1, 'ambiguous or missing method '+name)
        table, start = hits[0]
        length = min(0x4000, min(v for v in table if v > start) - start)
        at = kc.file_offset(start, length)
        ops = {pc-start: ins+' '+args for pc, _, ins, args in
               decoder.disasm_lite(data[at:at+length], start)}
        for pos, expected in facts:
            require((ops.get(pos, '').split(' ')[0] == expected if ' ' not in expected else
                     ops.get(pos) == expected), f'{name} changed at method offset {pos:#x}')

    slots = {'getHW_ADDR': 524, 'setWCL_LEAVE_NETWORK': 603, 'setWCL_REASSOC': 604,
             'setWCL_SCAN_ABORT': 609, 'setWCL_JOIN_ABORT': 612,
             'setWCL_SCAN_REQ': 614, 'setWCL_ASSOCIATE': 615}
    for name, slot in slots.items():
        check('apple80211'+name, (44, 'mov x17, #0xd28'), (120, f'mov x17, #{slot*8:#x}'))
    check('getPOWER', (32, 'cmp w8, #0x18'), (68, 'mov w4, #0x18'))
    check('apple80211getPOWER', (160, 'mov x17, #0xd08'))
    check('AppleBCMWLANCore::getPOWER', (20, 'mov w9, #1'), (24, 'stp w9, w8, [x2, #4]'))
    check('getCHANNEL', (32, 'cmp w8, #0x10'), (68, 'mov w4, #0x10'))
    check('apple80211getCHANNEL', (128, 'mov x17, #0xf20'))
    check('AppleBCMWLANCore::getCHANNEL', (540, 'add x1, x21, #4'))
    check('getHW_ADDR', (32, 'cmp w8, #0xc'), (68, 'mov w4, #0xc'))
    check('AppleBCMWLANCore::getHW_ADDR', (32, 'mov w8, #1'), (36, 'str w8, [x1]'),
          *((56+20*i, f'strb w8, [x1, #{4+i}]') for i in range(6)))
    check('IO80211ScanRequest::getScanRequestForDriver',
          (44, 'mov x19, x1'), (96, 'str w8, [x1, #0x14]'), (108, 'str w9, [x1, #0x1c]'),
          (120, 'stp q1, q0, [x1, #0x20]'), (144, 'stp w9, w25, [x1, #0x50]'),
          (148, 'add x23, x1, #0x58'), (160, 'mov w2, #0x12c0'),
          (0x1ec, 'str w8, [x19, #0x40]'), (0xd4, 'str w9, [x19, #0x154c]'))
    check('WCLJoinRequest::fillAssocCandidatesList',
          (0x30, 'str wzr, [x1, #0x214]'), (0x124, 'strh w0, [x20, #0xd4]'),
          (0x130, 'stp q1, q0, [x20, #0x20]'))
    check('WCLJoinRequest::addAssocCandidates',
          (44, 'add x8, x2, #0x218'), (48, 'ldr w9, [x2, #0x214]'),
          (52, 'add x9, x9, x9, lsl #3'), (56, 'lsl x9, x9, #1'), (180, 'add x1, x23, #4'))
    # Unsigned comparison of (total - 0x845) against -0x802 rejects
    # totals outside [0x44, 0x844]. Never truncate an IE to fit.
    check('WCLMngFrameRouter::scanResultEventHandler',
          (48, 'ldr x8, [x20, #8]'), (52, 'sub x8, x8, #0x845'),
          (56, 'cmn x8, #0x802'), (60, 'b.ls'), (64, 'add x2, x1, #0x44'))
    check('IO80211BSSBeacon::setBeaconDataFromMsg',
          (0x6c, 'add x1, x20, #0x29'), (0x84, 'ldrh w9, [x20, #0x3a]'),
          (0x8c, 'ldrh w9, [x20, #0x38]'), (0xc4, 'ldrh w9, [x20, #4]'),
          (0xc8, 'ldrb w10, [x20, #0x27]'), (0xdc, 'ldr w26, [x20, #0x40]'),
          (0xe0, 'ldrb w24, [x20, #0x26]'), (0x130, 'ldr w1, [x20, #0x30]'))
    check('WCLJoinRequest::updateAuthAssocStatus',
          (204, 'add x1, x20, #5'), (392, 'ldur d0, [x20, #0x14]'))
    check('WCLJoinRequest::updateConnectCompleteEvent',
          (28, 'ldur d0, [x1, #0xc]'), (36, 'ldr w9, [x1]'))
    check('WCLScanManager::handleScanComplete', (48, 'ldr w21, [x1]'))
    return dict(stock_sha256=digest, slots=slots, gate=421, address_bytes=12,
                power_slot=417, channel_slot=484, power_bytes=24, channel_bytes=16,
                scan_channel_bytes=4800, candidate_stride=18, header=68, max_ie=2048,
                event_delivery='not tested')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kernel', type=Path)
    parser.add_argument('stock', type=Path)
    args = parser.parse_args()
    print(json.dumps(inspect(args.kernel, args.stock), indent=2))
