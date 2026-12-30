# SPDX-License-Identifier: MIT
"""Prove the 26B123 facts that the native join relies on, from Apple's own code."""
from pathlib import Path
import runpy

# Offsets inside each method. A different build fails here, not on the tablet.
FACTS = {
    # Pool allocation provides a handle, without a submission queue.
    # prepare(nullptr,0,0) supplies direction zero and binds the buflets.
    # The source is saved at +0x38. A completion queue is not a source.
    '__ZN15IOSkywalkPacket23acquireWithPacketHandleEyj': {
        0xc: 'str x1, [x0, #0x28]', 0x10: 'strh w8, [x0, #0x58]', 0x14: 'ret'},
    '__ZN15IOSkywalkPacket7prepareEP20IOSkywalkPacketQueueyj': {
        0x20: 'mov x19, x3', 0x24: 'mov x20, x1', 0x38: 'mov x2, x0',
        0x2c: 'cbz x1, #{base+0x48}', 0x40: 'mov w0, #0',
        0x48: 'mov w2, #0', 0x5c: 'mov x17, #0x1a8', 0x74: 'mov x1, x20'},
    '__ZN15IOSkywalkPacket16prepareWithQueueEP20IOSkywalkPacketQueuejj': {
        0x24: 'mov x20, x1', 0x2c: 'str wzr, [x0, #0x64]', 0xa8: 'mov x1, #0',
        0xd4: 'str x25, [x8, x23, lsl #3]',
        0xf0: 'str w23, [x21, #0x64]', 0xf4: 'str x20, [x21, #0x38]'},
    '__ZNK15IOSkywalkPacket20getPacketBufferCountEv': {4: 'ldr w0, [x0, #0x64]'},
    '__ZN25IOSkywalkPacketBufferPool16deallocatePacketEP15IOSkywalkPacket': {
        0x28: 'ldrh w8, [x1, #0x58]', 0x30: 'mov x1, x21'},
    # Both return paths must tolerate a null source. Pool release may
    # callback via getSourceQueue. Normal RX enqueue supplies direction
    # two and completes the packet before returning success.
    '__ZNK15IOSkywalkPacket14getSourceQueueEv': {4: 'ldr x0, [x0, #0x38]'},
    '__ZN25IOSkywalkPacketBufferPool22completePreparedPacketEP15IOSkywalkPacket': {
        0x44: 'mov x1, #0', 0x60: 'cmp w20, #2', 0x68: 'cbz x0, #{base+0xc0}',
        0x7c: 'mov x17, #0x240', 0xb8: 'movk x17, #0x25fe, lsl #48'},
    '__ZN15IOSkywalkPacket17completeWithQueueEP20IOSkywalkPacketQueuejj': {
        0x20: 'mov x22, x2', 0x80: 'cmp w22, #2', 0x90: 'ldr x0, [x21, #0x38]',
        0x94: 'cbz x0, #{base+0xc8}', 0xa8: 'mov x17, #0x240',
        0xc0: 'movk x16, #0x25fe, lsl #48'},
    '__ZN26IOSkywalkRxCompletionQueue27enqueuePacketsForNetworkingEPKP15IOSkywalkPacketjj': {
        0xd0: 'add x8, x16, #0x1b8', 0xdc: 'mov x1, x20', 0xe0: 'mov w2, #2',
        0xec: 'movk x17, #0x777f, lsl #48'},
    '__ZN26IOSkywalkRxCompletionQueue14enqueuePacketsEPKP15IOSkywalkPacketjj': {
        0x98: 'mov w20, #0', 0xa4: 'mov x0, x20'},
    # WCLNetManager requests a fixed beacon reply at association. The
    # address and variable IE offset are shared with scan-result events.
    '__Z25apple80211getWCL_BSS_INFOP23IO80211SkywalkInterfaceP21apple80211_beacon_msg': {
        0x38: 'mov w1, #0x1b1', 0x78: 'mov x17, #0x10c8'},
    '__ZN13WCLNetManager9updateBssEbbbiR30apple80211_bssid_change_reason': {
        0x50: 'mov w0, #0x844', 0x70: 'mov w1, #0x1b1', 0x84: 'mov w6, #0x844',
        0x98: 'add x0, x19, #0x29', 0xb0: 'add x2, x19, #0x44'},
    '__ZN13WCLNetManager14verifyLinkDownEPv': {
        0x38: 'mov w0, #0x844', 0x50: 'mov w1, #0x1b1', 0x64: 'mov w6, #0x844'},
    # A failed extended query or Fast Lane update propagates through
    # setCurrentBSS to the leave path of updateBss.
    '__Z34apple80211getWCL_EXTENDED_BSS_INFOP23IO80211SkywalkInterfaceP28apple80211_extended_bss_info': {
        0x38: 'mov w1, #0x1cc', 0x78: 'mov x17, #0x1100'},
    '__Z33apple80211setWCL_UPDATE_FAST_LANEP23IO80211SkywalkInterfaceP19apple80211_fastlane': {
        0x38: 'mov w1, #0x1f6', 0x78: 'mov x17, #0x1430'},
    '__ZN13WCLNetManager13setCurrentBSSEP12WCLBSSBeaconbR30apple80211_bssid_change_reason': {
        0xa4: 'mov w0, #0x224', 0xfc: 'mov w1, #0x1cc', 0x110: 'mov w6, #0x224',
        0x118: 'mov x25, x0', 0x140: 'add x1, x20, #0xe4',
        0x180: 'mov w1, #0x1f6', 0x188: 'mov w4, #2', 0x324: 'add x1, x20, #0x120'},
    '__ZN22AppleBCMWLANNetAdapter18getExtendedBssInfoEP28apple80211_extended_bss_info': {
        0x3c: 'add x1, x19, #0xbc', 0x58: 'add x1, x19, #0x120'},
    '__Z28mapBcomRatesetToAppleRatesetP24apple80211_rate_set_dataP10wl_rateset': {
        0x14: 'strh w9, [x0, #4]', 0x2c: 'add x11, x0, #8', 0x34: 'ubfx w12, w12, #1, #6',
        0x40: 'str w12, [x14, #4]', 0x48: 'lsr w12, w12, #7', 0x4c: 'str w12, [x14, #8]'},
    '__ZN25AppleBCMWLANInfraProtocol23setWCL_UPDATE_FAST_LANEEP19apple80211_fastlane': {
        0x20: 'ldrb w8, [x1]', 0x38: 'ldrb w8, [x20, #1]'},
    # apple80211_key goes to +0x40 as a whole, name, RSN IE and count around it.
    '__ZN14WCLJoinRequest23fillAssocCandidatesListEP25apple80211AssocCandidates29apple80211_battery_save_modesb': {
        0x30: 'str wzr, [x1, #0x214]', 0xa4: 'ldr d0, [x23, #0x38]', 0xa8: 'str d0, [x20, #0x10]',
        0xc4: 'stp w9, w8, [x20, #0x18]', 0x124: 'strh w0, [x20, #0xd4]', 0x130: 'stp q1, q0, [x20, #0x20]',
        0x15c: 'ldur q16, [x8, #0x6c]', 0x160: 'stp q16, q7, [x20, #0x40]', 0x174: 'str w9, [x20, #0xd0]'},
    # At most 64 key bytes, then the receive counter at +0x50 of the key.
    '__ZN14WCLJoinRequest31checkValidationForApple80211KeyEP14apple80211_key': {
        0x28: 'ldr w8, [x1, #4]', 0x2c: 'cmp w8, #0x41', 0x34: 'ldr w8, [x20, #0x50]'},
    # 17 s for a join, 23 s with EAP. The driver answers after 16 s at the latest.
    '__ZN14WCLJoinManager14getJoinTimeOutEP14WCLJoinRequest': {
        0x20: 'mov w8, #0x4268', 0x24: 'mov w9, #0x59d8', 0x2c: 'csel w0, w9, w8, ne'},
    # The cipher word selects 6 (PMK) and 10 (passphrase).
    '__ZN23AppleBCMWLANJoinAdapter6setKeyEP14apple80211_keybPht': {
        0x98: 'ldr w21, [x20, #8]', 0x9c: 'cmp w21, #6', 0xa4: 'cmp w21, #0xa', 0x218: 'ldr w8, [x20, #4]'},
}


def facts(image):
    import capstone as cs
    md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
    md.skipdata = True
    table = {}
    for bundle in ('com.apple.iokit.IOSkywalkFamily', 'com.apple.iokit.IO80211Family', 'com.apple.driver.AppleBCMWLANCore'):
        table.update({n: v for n, k, _, _, v in image.symbols(image.macho(bundle)) if k & 14 == 14 and v})
    for name, want in FACTS.items():
        if name not in table:
            raise ValueError('missing method '+name)
        size = max(want)+4
        off = image.file_offset(table[name], size)
        seen = {pc-table[name]: (ins+' '+args).strip()
                for pc, _, ins, args in md.disasm_lite(image.data[off:off+size], table[name])}
        for at, op in want.items():
            if op.endswith('}') and '#{base+' in op:
                prefix, delta = op[:-1].split('{base+')
                op = prefix+hex(table[name]+int(delta, 0))
            if seen.get(at) != op:
                raise ValueError(f'{name} changed at {at:#x}: {seen.get(at)}')


def check(parser, stock, linked):
    base = Path(__file__).resolve().parent.parent/'queue'
    runpy.run_path(str(base/'address/audit.py'))['check'](parser, stock, linked)
    facts(parser(stock.read_bytes()))
    if b'YudiWifi: join refused' not in linked.data:
        raise ValueError('missing native join')
    if b'YudiWirelessPending' in linked.data or b'YudiWifi: association rows=' in linked.data:
        raise ValueError('confirmation code is still linked')
