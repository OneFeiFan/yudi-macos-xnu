// SPDX-License-Identifier: MIT
#pragma once
// Declaration-only references for the 26B123 link experiment. These are
// foreign objects. Never construct, index, size or inspect their storage.
#include "wifi-interface.h"
class IOSkywalkPacket;
class IOSkywalkPacketBufferPool : public OSObject {
public:
    // Approved fields end at the optional DMA pointer. Keep the trailing
    // reserved word zero, as in the same-KC DriverKit pool adapter.
    struct PoolOptions {
        unsigned packets, buffers, bufferBytes, fragments, segmentBytes, flags;
        const void *dma;
        UInt64 reserved;
    };
    static IOSkywalkPacketBufferPool *withName(const char *, OSObject *, unsigned, const PoolOptions *);
    IOReturn allocatePacket(IOSkywalkPacket **, unsigned);
    void deallocatePacket(IOSkywalkPacket *);
};
static_assert(sizeof(IOSkywalkPacketBufferPool::PoolOptions) == 40, "pool input extent");
class IOSkywalkPacket {
public:
    unsigned getPacketBufferCount() const;
    unsigned getBufferSize() const;
    unsigned getDataLength() const;
    unsigned short getDataOffset() const;
    unsigned char *getDataVirtualAddress() const;
    IOSkywalkPacketBufferPool *getPacketBufferPool() const;
    IOReturn setDataOffsetAndLength(unsigned short, unsigned);
};
class IOSkywalkPacketQueue : public IOEventSource {};
class IOSkywalkTxSubmissionQueue : public IOSkywalkPacketQueue {
public:
    using Action = unsigned (*)(OSObject *, IOSkywalkTxSubmissionQueue *,
                                IOSkywalkPacket *const *, unsigned, void *);
    static IOSkywalkTxSubmissionQueue *withPool(IOSkywalkPacketBufferPool *, unsigned, unsigned,
                                                OSObject *, Action, void *, unsigned);
};
class IOSkywalkTxCompletionQueue : public IOSkywalkPacketQueue {
public:
    using Action = unsigned (*)(OSObject *, IOSkywalkTxCompletionQueue *, IOSkywalkPacket **,
                                unsigned, void *);
    static IOSkywalkTxCompletionQueue *withPool(IOSkywalkPacketBufferPool *, unsigned, unsigned,
                                                OSObject *, Action, void *, unsigned);
    IOReturn enqueuePackets(IOSkywalkPacket *const *, unsigned, unsigned);
};
class IOSkywalkRxCompletionQueue : public IOSkywalkPacketQueue {
public:
    using Action = unsigned (*)(OSObject *, IOSkywalkRxCompletionQueue *, IOSkywalkPacket **,
                                unsigned, void *);
    static IOSkywalkRxCompletionQueue *withPool(IOSkywalkPacketBufferPool *, unsigned, unsigned,
                                                OSObject *, Action, void *, unsigned);
    IOReturn enqueuePackets(IOSkywalkPacket *const *, unsigned, unsigned);
};
