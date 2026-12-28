# SPDX-License-Identifier: MIT
"""Check the 26B123 pool, event-source and queue contracts before compiling."""
import hashlib
import struct

SKY = 'com.apple.iokit.IOSkywalkFamily'


def check(kc, stock, symbols, names, require, header):
    import capstone
    require(hashlib.sha256(header.read_bytes()).hexdigest() ==
            '7a60c2dfe5ad1209f94ed62c684b8c3d830a9e51960536be1eeba2090004e925',
            'unreviewed kern_pbufpool_init header')
    decoder = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)
    blob = stock.read_bytes()
    keys = [(k, v) for (b, k), v in symbols.items() if b == SKY and k.startswith('__Z')]
    by_name = {n: (k, v) for n, (k, v) in zip(names([k for k, _ in keys]), keys)}
    by_va = {v: n for n, (_, v) in by_name.items()}
    kernel = {v: n for (b, n), v in symbols.items() if b == 'com.apple.kernel'}

    def one(prefix):
        hits = [k for k in by_name if k.startswith(prefix) and k.endswith((')', ') const'))]
        require(len(hits) == 1, f'unknown Skywalk signature {prefix}')
        return by_name[hits[0]]

    def instructions(va, count):
        pos = kc.file_offset(va, count)
        return {pc-va: (op+' '+args).strip()
                for pc, _, op, args in decoder.disasm_lite(blob[pos:pos+count], va)}

    def match(method, facts):
        _, va = one(method)
        code = instructions(va, max(facts)+4)
        for i, expect in facts.items():
            op = code.get(i, '')
            require(op == expect or op.startswith(expect+' #'), f'unreviewed {method} +{i:#x}')
        return code

    def literal(code, at, width):
        page = int(code[at].split('#')[1], 16)
        offset = int(code[at+4].split('#')[1].strip(']'), 16)
        pos = kc.file_offset(page+offset, width)
        return blob[pos:pos+width]

    def call_target(op):
        va = int(op.split('#')[-1], 16)
        stub = instructions(va, 8)
        return int(stub[0].split('#')[1], 16) + int(stub[4].split('#')[1], 16)

    pool = 'IOSkywalkPacketBufferPool::'
    eth = 'IOSkywalkEthernetInterface::'
    op = match(pool+'initWithName(char const*, OSObject*',
               {0x40: 'cmp w3, #2', 0x48: 'mov x20, x4', 0x108: 'ldr w8, [x20, #0x14]',
                0x120: 'cmp w22, #2', 0x128: 'cmp w22, #0', 0x160: 'lsr w11, w8, #6',
                0x164: 'and w11, w11, #0x40', 0x168: 'and w8, w8, #0x2000',
                0x188: 'str w9, [sp, #0x38]', 0x19c: 'str w8, [sp, #0x7c]',
                0x1a8: 'ldr q1, [x20]', 0x1ac: 'tbl v0.16b, {v1.16b}, v0.16b',
                0x1b0: 'stur q0, [sp, #0x80]', 0x1b4: 'ldr w8, [x20, #0x10]',
                0x1b8: 'str w8, [sp, #0x90]', 0x224: 'add x0, sp, #0x38',
                0x230: 'bl', 0x39c: 'ldr x8, [x20, #0x18]'})
    require(literal(op, 0x1a0, 16) == bytes([*range(4), *range(12,16), *range(4,12)]),
            'packet/frag/buflet/bufsize mapping changed')
    adapter = match('IOUserNetworkPacketBufferPool::_Create_Impl',
                    {0x60: 'str d0, [sp, #8]', 0x68: 'str w8, [sp, #0x10]',
                     0x74: 'stur d0, [sp, #0x14]', 0x90: 'stp xzr, xzr, [sp, #0x20]',
                     0x164: 'add x3, sp, #8'})
    require(literal(adapter, 0x6c, 8) == struct.pack('<II', 1, 0), 'single-fragment defaults')
    alloc = match(pool+'allocatePacket(unsigned int, IOSkywalkPacket**',
                  {0x54: 'bl', 0xd0: 'mov w21, #0', 0xd4: 'str x22, [x19]'})
    _, va = one(pool+'allocatePacket(unsigned int, IOSkywalkPacket**')
    require(alloc[0x48] == f'tbnz w3, #0, #{va+0x54:#x}', 'nonblocking option changed')
    reg, _ = one(eth+'initRegistrationInfo('+eth+'RegistrationInfo*, unsigned int, unsigned long)')
    init = match(eth+'initRegistrationInfo', {0x1c:'cmp w2, #1', 0x20:'mov w8, #0x130',
                 0x2c:'cset w20, ne', 0xac:'str d0, [x1]', 0x1a0:'mov x0, x20'})
    require(literal(init,0x8c,8) == struct.pack('<II',1,304),'interface version or size')
    # This accessor returns the buffer start, not the payload offset.
    # Validate both the arithmetic and the callees used in this KC.
    vaop = match('IOSkywalkPacket::getDataVirtualAddress',
                 {0x20:'bl', 0x24:'bl', 0x30:'bl', 0x34:'add x0, x0, x20', 0x40:'retab'})
    for pos, target in [(0x20,'IOSkywalkPacketBuffer::getMemorySegment() const'),
                        (0x24,'IOSkywalkMemorySegment::getVirtualAddress() const'),
                        (0x30,'IOSkywalkPacketBuffer::getMemorySegmentOffset() const')]:
        require(by_va.get(int(vaop[pos].split('#')[1],16)) == target, 'unreviewed buffer accessor')
    match('IOSkywalkPacket::setDataOffsetAndLength', {0x34:'add w9, w2, w1',
                                                       0x54:'bl', 0x58:'cbnz w0,'})
    match('IOSkywalkTxSubmissionQueue::legacyDequeue', {0xc0:'mov x3, x20', 0xec:'cmp w0, w20',
                                                        0x114:'add w9, w9, w0'})
    match('IOSkywalkTxSubmissionQueue::initWithPool', {0x24:'cmp w3, #8', 0x38:'cmp w22, #0x1f'})
    for direction in ('Tx', 'Rx'):
        name = 'IOSkywalk'+direction+'CompletionQueue::'
        match(name+'initWithPool', {0x2c:'cmp w2, #2'})
        match(name+'enqueuePackets(IOSkywalkPacket* const*',
              {0x18:'mov w20, #0x2c2', 0x94 if direction=='Tx' else 0x98:'mov w20, #0'})
    parents = {'IOSkywalkPacketBufferPool':'__ZN8OSObject10gMetaClassE',
               'IOSkywalkPacketQueue':'__ZN13IOEventSource10gMetaClassE',
               **{'IOSkywalk'+k+'Queue':'IOSkywalkPacketQueue::gMetaClass'
                  for k in ('TxSubmission','TxCompletion','RxCompletion')}}
    expected = {by_name[k+'::superClass'][1]: n for k, n in parents.items()}
    expected[call_target(op[0x230])] = '_kern_pbufpool_create'
    expected[call_target(alloc[0x54])] = '_kern_pbufpool_alloc_nosleep'
    actual = {site:kernel.get(addr,by_va.get(addr))
              for site, _, addr, *_ in kc.chained_sites() if site in expected}
    require(actual==expected, 'wrong allocator or queue hierarchy')
    return (f'public: bool initBSDInfo(void *, unsigned, unsigned long) __asm__("{reg}");',
            dict(registration=reg, parents=parents, pool=['packets','buffers','bytes','fragments',
                 'segment','flags','dma'], allocation='kern_pbufpool_alloc_nosleep',
                 tx='legacy consumed prefix', buffer='one fragment, no DMA'))
