# SPDX-License-Identifier: MIT
"""Match only the reviewed 26B123 Skywalk interface contract to the owner-supplied KC."""
SKY = 'com.apple.iokit.IOSkywalkFamily'
RADIO = 'com.apple.iokit.IO80211Family'
GETTERS = {293: ('IOSkywalkNetworkInterface::getBSDInterface() const', 'void *', 'bsdInterface() const'),
           442: ('IO80211SkywalkInterface::getRxCompQueue()', 'IOSkywalkPacketQueue *', 'getRxCompQueue()'),
           443: ('IO80211SkywalkInterface::getTxCompQueue()', 'IOSkywalkPacketQueue *', 'getTxCompQueue()'),
           444: ('IO80211SkywalkInterface::getTxSubQueue(apple80211_wme_ac)', 'IOSkywalkPacketQueue *',
                 'getTxSubQueue(apple80211_wme_ac)'),
           445: ('IO80211SkywalkInterface::getTxPacketPool()', 'IOSkywalkPacketBufferPool *', 'getTxPacketPool()'),
           446: ('IO80211SkywalkInterface::getRxPacketPool()', 'IOSkywalkPacketBufferPool *', 'getRxPacketPool()'),
           449: ('IO80211SkywalkInterface::getNumTxQueues()', 'unsigned', 'getNumTxQueues()')}


def project(kc, stock, symbols, protocol, names, require):
    import capstone
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    blob = stock.read_bytes()

    def check(va, span, facts):
        pos = kc.file_offset(va, span)
        ops = {pc-va: (op+' '+args).strip()
               for pc, _, op, args in decoder.disasm_lite(blob[pos:pos+span], va)}
        for off, fact in facts.items():
            require(ops.get(off) == fact, f'unknown Skywalk contract offset {off:#x}')

    getters = {}
    for i, (method, ret, declaration) in GETTERS.items():
        key = protocol[i]
        require(names([key]) == [method], f'changed Skywalk slot {i}')
        if i != 293:
            value = 'w0' if i == 449 else 'x0'
            check(symbols[RADIO, key], 12, {4: 'mov '+value+', #0', 8: 'ret'})
        else:
            check(symbols[SKY, key], 16, {8: 'ldr x0, [x8, #8]', 12: 'ret'})
        getters[i] = f'public: virtual {ret} {declaration} __asm__("{key}");'

    candidates = [(group, key) for group, key in symbols if group in (RADIO, SKY)
                  and key.startswith('__ZN') and
                  any(t in key for t in ('registerInfraEthernetInterface', 'deregisterEthernetInterface',
                                         'copyRegistrationInfo'))]
    labels = names([s for _, s in candidates])
    def exact(group, method):
        matches = [(b, key) for (b, key), n in zip(candidates, labels) if b == group and n == method]
        require(len(matches) == 1, f'missing or ambiguous {method}')
        b, key = matches[0]
        return key, symbols[b, key]

    ethernet = 'IOSkywalkEthernetInterface::'
    bind, va = exact(RADIO, 'IO80211InfraInterface::registerInfraEthernetInterface('
                     + ethernet+'RegistrationInfo*, IOSkywalkPacketQueue**, unsigned int, '
                     'IOSkywalkPacketBufferPool*, IOSkywalkPacketBufferPool*)')
    check(va, 0x1d8, {0xb0: 'ldrb w9, [x23, #0x108]', 0xc4: 'ldrb w14, [x23, #0x10d]',
                        0x134: 'mov w6, #0', 0x13c: 'mov x25, x0', 0x1b4: 'mov x0, x25'})
    unbind, va = exact(SKY, ethernet+'deregisterEthernetInterface(unsigned int)')
    check(va, 0x58, {0x1c: 'mov x20, x0', 0x48: 'mov x0, x20'})
    _, va = exact(SKY, ethernet+'copyRegistrationInfo('+ethernet+'RegistrationInfo const*)')
    check(va, 0xa8, {0x2c: 'cmp w8, #1', 0x38: 'cmp w8, #0x130',
                      0x60: 'mov w2, #0x130', 0x94: 'add x2, x8, #0x108', 0x9c: 'mov w3, #6'})
    extra = [f'public: IOReturn bindBSD(void *, IOSkywalkPacketQueue **, unsigned, '
             f'IOSkywalkPacketBufferPool *, IOSkywalkPacketBufferPool *) __asm__("{bind}");',
             f'public: IOReturn unbindBSD(unsigned) __asm__("{unbind}");']
    return getters, extra, dict(registration_bytes=304, address_offset=264,
                                getters={i: m[0] for i, m in GETTERS.items()},
                                bind=bind, unbind=unbind, queues='external owner required')
