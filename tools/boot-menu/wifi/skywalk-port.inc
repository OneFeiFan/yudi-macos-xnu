// SPDX-License-Identifier: MIT
// Scoped to the offline 26B123 probe. Operations are serialized by the
// station workloop. Registration alone never borrows xnu0 from Ethernet.
void YudiStationProbe::releaseQueues()
{
    IOSkywalkPacketQueue *q[] = {submit, txComplete, rxComplete};
    while (attachedQueues) loop->removeEventSource(q[--attachedQueues]);
    OSSafeReleaseNULL(rxComplete);
    OSSafeReleaseNULL(txComplete);
    OSSafeReleaseNULL(submit);
    OSSafeReleaseNULL(rxPool);
    OSSafeReleaseNULL(txPool);
}

IOReturn YudiStationProbe::provision(yw_transfer &r)
{
    if (network.holder || changing || session->cursor.active || txPool) return kIOReturnBusy;
    if (r.owner || r.serial || r.queues || r.lease) return kIOReturnBadArgument;
    yw_queues q{};
    q.station = session->identity;
    q.holder = this;
    if (!initBSDInfo(q.registration, 1, sizeof q.registration) ||
        yw_u32(q.registration) != 1 || yw_u32(q.registration+4) != sizeof q.registration)
        return kIOReturnNotReady;
    __builtin_memcpy(q.registration + YW_REG_MAC, q.station.addr, sizeof q.station.addr);
    // One ordinary network packet per buffer. No DMA, TSO or fragments.
    const IOSkywalkPacketBufferPool::PoolOptions opt{256,256,2048,1,0,0x2000,nullptr,0};
    txPool = IOSkywalkPacketBufferPool::withName("yudi.tx", this, 1, &opt);
    if (txPool) rxPool = IOSkywalkPacketBufferPool::withName("yudi.rx", this, 1, &opt);
    if (rxPool) submit = IOSkywalkTxSubmissionQueue::withPool(
        txPool, 64, 0, this, &submitPackets, this, 0);
    if (submit) txComplete = IOSkywalkTxCompletionQueue::withPool(
        txPool, 64, 1, this, nullptr, nullptr, 0);
    if (txComplete) rxComplete = IOSkywalkRxCompletionQueue::withPool(
        rxPool, 64, 2, this, nullptr, nullptr, 0);
    if (!rxComplete) {
        releaseQueues();
        return kIOReturnError;
    }
    q.txPool = txPool;
    q.rxPool = rxPool;
    q.submit = submit;
    q.txComplete = txComplete;
    q.rxComplete = rxComplete;
    IOSkywalkPacketQueue *queues[] = {submit, txComplete, rxComplete};
    for (auto *source : queues) {
        IOReturn status = loop->addEventSource(source);
        if (status) {
            releaseQueues();
            return status;
        }
        ++attachedQueues;
    }
    r.queues = &q;
    r.owner = this;
    IOReturn status = bindInterface(r);
    r.queues = nullptr;
    if (!network.holder) {
        releaseQueues();
        r.owner = nullptr;
        r.serial = 0;
    }
    // If deregistration failed, keep the ticket for a later unbind.
    return status;
}

bool YudiStationProbe::completeTx()
{
    if (!pendingTx) return true;
    if (txComplete->enqueuePackets(&pendingTx, 1, 0) != kIOReturnSuccess) return false;
    pendingTx = nullptr;
    return true;
}

unsigned YudiStationProbe::submitPackets(OSObject *owner, IOSkywalkTxSubmissionQueue *queue,
                                        IOSkywalkPacket *const *packets, unsigned count, void *context)
{
    auto *s = static_cast<YudiStationProbe *>(owner);
    if (!s || s != context || !packets || !s->loop || !s->loop->inGate() ||
        s->pumping || !s->session->accepting || s->session->ending || s->session->notifying ||
        s->isInactive() || !s->netToken || !queue || s->submit != queue || s->disabled || s->changing)
        return 0;
    s->pumping = true;
    unsigned n = 0;
    while (s->completeTx() && n < count) {
        auto *p = packets[n];
        if (!p || p->getPacketBufferPool() != s->txPool || p->getPacketBufferCount() != 1) break;
        unsigned offset = p->getDataOffset(), length = p->getDataLength(), capacity = p->getBufferSize();
        auto *base = p->getDataVirtualAddress();
        if (!base || length < 14 || length > YW_FRAME_BYTES ||
            capacity < length || offset > capacity-length) break;
        yw_transfer tx{yw_io::transmit,nullptr,s,s->session->identity.generation,s->attachment,
                       base+offset,length,s->netToken};
        if (s->doTransfer(tx)) break;
        // Consumed even if the completion FIFO is busy. Retry only that
        // completion, never retransmit or free a stack-owned TX packet.
        s->pendingTx = p;
        ++n;
    }
    s->pumping = false;
    return n;
}

IOReturn YudiStationProbe::pump()
{
    if (!rxPool || pumping) return kIOReturnBusy;
    pumping = true;
    IOReturn rc = kIOReturnBusy;
    IOSkywalkPacket *p = nullptr;
    if (completeTx()) rc = rxPool->allocatePacket(&p, 1); // kern_pbufpool_alloc_nosleep
    if (!rc) {
        rc = kIOReturnError;
        if (p && p->getPacketBufferPool() == rxPool && p->getPacketBufferCount() == 1 &&
            p->getBufferSize() >= YW_FRAME_BYTES && p->getDataVirtualAddress()) {
            yw_transfer rx{yw_io::receive,nullptr,this,session->identity.generation,attachment,
                           p->getDataVirtualAddress(),YW_FRAME_BYTES,netToken};
            rc = doTransfer(rx);
            if (!rc) rc = p->setDataOffsetAndLength(0, rx.count);
            if (!rc) rc = rxComplete->enqueuePackets(&p, 1, 0);
        }
        // Only a successful enqueue transfers ownership to the stack.
        if (p && rc) rxPool->deallocatePacket(p);
    }
    pumping = false;
    return rc;
}
