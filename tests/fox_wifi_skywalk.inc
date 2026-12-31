// SPDX-License-Identifier: MIT
// Foreign classes are constructed only in this in-process IOKit model.
struct ModelPacket : IOSkywalkPacket {
    IOSkywalkPacketBufferPool *pool;
    unsigned fragments=1, capacity=2048, len=0;
    unsigned short start=0;
    unsigned char bytes[2048]{};
    explicit ModelPacket(IOSkywalkPacketBufferPool *p) : pool(p) {}
};
static unsigned factoryStep, failFactory, txDone, rxDone, rxReturned, rxAllocated;
static bool blockTx, blockRx, noMemory, rejectSize;
static IOSkywalkTxSubmissionQueue::Action callback;
static OSObject *target;
static IOSkywalkTxSubmissionQueue *submission;
static bool asked;                       // the driver wants more packets

IOSkywalkPacketBufferPool *IOSkywalkPacketBufferPool::withName(
    const char *name,OSObject *owner,unsigned kind,const PoolOptions *opt)
{
    if (!strcmp(name,"yudi.tx")) factoryStep=0;
    assert(!strcmp(name,factoryStep ? "yudi.rx" : "yudi.tx") && owner && kind==1);
    assert(opt && opt->fragments==1 && opt->packets==opt->buffers && opt->packets>=64);
    assert(opt->bufferBytes==2048 && !opt->dma && !opt->reserved && !opt->segmentBytes);
    if (++factoryStep==failFactory) return nullptr;
    return new IOSkywalkPacketBufferPool;
}
IOReturn IOSkywalkPacketBufferPool::allocatePacket(IOSkywalkPacket **out,unsigned flags)
{
    assert(!*out && flags==1);
    if (noMemory) return kIOReturnBusy;
    *out=new ModelPacket(this); ++rxAllocated;
    return kIOReturnSuccess;
}
void IOSkywalkPacketBufferPool::deallocatePacket(IOSkywalkPacket *p)
{
    assert(p && p->getPacketBufferPool()==this);
    delete static_cast<ModelPacket *>(p); ++rxReturned;
}
#define FIELD static_cast<const ModelPacket *>(this)
unsigned IOSkywalkPacket::getPacketBufferCount() const { return FIELD->fragments; }
unsigned IOSkywalkPacket::getBufferSize() const { return FIELD->capacity; }
unsigned IOSkywalkPacket::getDataLength() const { return FIELD->len; }
unsigned short IOSkywalkPacket::getDataOffset() const { return FIELD->start; }
unsigned char *IOSkywalkPacket::getDataVirtualAddress() const { return const_cast<unsigned char *>(FIELD->bytes); }
IOSkywalkPacketBufferPool *IOSkywalkPacket::getPacketBufferPool() const { return FIELD->pool; }
#undef FIELD
IOReturn IOSkywalkPacket::setDataOffsetAndLength(unsigned short offset,unsigned n)
{
    assert(!offset && n==64);
    if (rejectSize) return kIOReturnError;
    static_cast<ModelPacket *>(this)->len=n;
    return kIOReturnSuccess;
}

IOReturn IOSkywalkTxSubmissionQueue::requestDequeue(void *, unsigned)
{
    assert(open && loop.inGate());
    asked = true;
    return kIOReturnSuccess;
}
IOSkywalkTxSubmissionQueue *IOSkywalkTxSubmissionQueue::withPool(
    IOSkywalkPacketBufferPool *pool,unsigned count,unsigned index,OSObject *owner,
    Action action,void *ctx,unsigned flags)
{
    assert(pool && count==64 && !index && owner && owner==ctx && action && !flags);
    if (++factoryStep==failFactory) return nullptr;
    callback=action; target=owner;
    return submission=new IOSkywalkTxSubmissionQueue;
}
#define MODEL_COMPLETION(T, IDX) \
T *T::withPool(IOSkywalkPacketBufferPool *pool,unsigned n,unsigned i,OSObject *owner, \
               Action action,void *ctx,unsigned flags) { \
    assert(pool && n==64 && i==IDX && owner==target && !ctx && !action && !flags); \
    if (++factoryStep==failFactory) return nullptr; \
    return new T; \
}
MODEL_COMPLETION(IOSkywalkTxCompletionQueue,1)
MODEL_COMPLETION(IOSkywalkRxCompletionQueue,2)
#undef MODEL_COMPLETION
IOReturn IOSkywalkTxCompletionQueue::enqueuePackets(IOSkywalkPacket *const *p,unsigned n,unsigned flags)
{
    assert(!flags && n==1 && p && (*p)->getDataLength()==64);
    if (blockTx) return kIOReturnBusy;
    ++txDone;
    return kIOReturnSuccess;
}
IOReturn IOSkywalkRxCompletionQueue::enqueuePackets(IOSkywalkPacket *const *p,unsigned n,unsigned flags)
{
    assert(!flags && n==1 && p && (*p)->getDataLength()==64 && !(*p)->getDataOffset());
    assert(!memcmp(incoming,(*p)->getDataVirtualAddress(),64));
    if (blockRx) return kIOReturnBusy;
    delete static_cast<ModelPacket *>(*p); ++rxDone;
    return kIOReturnSuccess;
}

static void replay_skywalk(IOService &provider)
{
    resources=&provider; exposed=true; lane=YwNetRoute{}; lane.init(&routeLock,enFrame);
    radioFlags=YW_RADIO_ON|YW_RADIO_ASSOC;
    sent=received=0; sendCount=64; receiveCount=0;
    auto *controller=yudi_wifi_start_radio(&provider);
    assert(controller);
    auto *s=static_cast<YudiStationProbe *>(controller->child);
    int base=objects;
    yw_transfer ticket{};
    auto op=[&](yw_io k) { ticket.op=k; return yudi_wifi_transfer(controller,&ticket); };
    auto provision=[&]{ ticket={}; factoryStep=0; return op(yw_io::provision); };
    auto cleared=[&]{ assert(objects==base && !registeredBSD && !s->getNumTxQueues() && activeQueues.empty()); };
    failDescriptor=true; assert(provision() && !factoryStep); failDescriptor=false;
    for (failFactory=1;failFactory<=5;++failFactory) { assert(provision()); cleared(); }
    failFactory=0;
    for (failSource=1;failSource<=3;++failSource) { assert(provision()); cleared(); }
    failSource=0;
    refuseBind=true; assert(provision()); refuseBind=false; cleared();
    zeroBSD=true; refuseRemoval=true;
    assert(provision()==kIOReturnBusy && registeredBSD && ticket.serial && activeQueues.size()==3);
    zeroBSD=false; refuseRemoval=false; assert(!op(yw_io::unbind)); cleared();
    assert(!provision() && activeQueues.size()==3 && ticket.owner==s && !ticket.queues && ticket.serial);
    assert(op(yw_io::pump)==kIOReturnNotReady && wiredPoll()); lane.endPoll();
    assert(!op(yw_io::borrow) && !wiredPoll());

    ModelPacket p(s->getTxPacketPool());
    p.start=16; p.len=64;
    memcpy(p.bytes+p.start+6,publishedStation.addr,6);
    IOSkywalkPacket *list[]={&p,&p};
    auto offer=[&](unsigned n){ return callback(target,submission,list,n,target); };
    gated=false; assert(!offer(1)); gated=true;
    p.fragments=2; assert(!offer(1)); p.fragments=1;
    p.capacity=65; assert(!offer(1) && !sent); p.capacity=2048;
    blockTx=true;
    assert(offer(2)==1 && !offer(1) && sent==1 && !txDone);
    assert(op(yw_io::pump)==kIOReturnBusy && !rxAllocated);
    blockTx=false; noMemory=true;
    assert(op(yw_io::pump)==kIOReturnBusy && txDone==1 && !rxAllocated && sent==1);
    noMemory=false;
    assert(op(yw_io::pump)==kIOReturnNotReady && rxReturned==1);
    receiveCount=64; memcpy(incoming,publishedStation.addr,6);
    rejectSize=true; assert(op(yw_io::pump)==kIOReturnError && rxReturned==2);
    rejectSize=false; blockRx=true; assert(op(yw_io::pump)==kIOReturnBusy && rxReturned==3);
    blockRx=false; assert(!op(yw_io::pump) && rxDone==1 && rxAllocated==4);
    rotateOnRead=true;
    assert(op(yw_io::pump)==kIOReturnError && !offer(1));
    assert(rxDone==1 && rxAllocated==rxDone+rxReturned);
    rotateOnRead=false; receiveCount=0; wiredDrain();
    auto previous=ticket;
    assert(!op(yw_io::unbind)); cleared();
    radioFlags|=YW_RADIO_ASSOC;
    assert(!provision() && !op(yw_io::borrow));
    previous.op=yw_io::pump;
    assert(yudi_wifi_transfer(controller,&previous)==kIOReturnNotReady);
    p.pool=s->getTxPacketPool(); blockTx=true;
    assert(offer(1)==1 && sent==2);
    assert(op(yw_io::unbind)==kIOReturnBusy && registeredBSD && activeQueues.size()==3);
    assert(!offer(1)); wiredDrain();
    blockTx=false; assert(!op(yw_io::unbind) && txDone==2 && sent==2);
    cleared();
    assert(!provision() && !op(yw_io::borrow));
    assert(yudi_wifi_terminate_radio(controller) && activeQueues.empty() && !registeredBSD);
    wiredDrain();
    // IOKit match calls start without a factory. Queue bring-up must not
    // borrow xnu0. A failed registration still allows the scan service.
    for (bool reject : {true,false}) {
        factoryStep=0;
        refuseBind=reject;
        controller=new YudiWifiAbi;
        assert(controller->init(nullptr) && controller->attach(resources) && controller->start(resources));
        assert(registeredBSD==!reject && wiredPoll());
        lane.endPoll();
        ticket={};
        if (reject) {
            assert(op(yw_io::current)==kIOReturnNotReady && activeQueues.empty());
        } else {
            assert(!op(yw_io::current) && ticket.owner && ticket.serial && !ticket.lease);
            assert(!op(yw_io::borrow) && !wiredPoll());
            assert(op(yw_io::current)==kIOReturnBusy);
            assert(!op(yw_io::giveBack)); wiredDrain();
        }
        assert(yudi_wifi_terminate_radio(controller) && !registeredBSD && activeQueues.empty());
    }
    lane.close();
    std::puts("WIFI-6 PASS: matched registration, factory and event source rollback, TX 2 sent/2 completed, RX 5 allocated/1 delivered/4 returned, stale ticket, stop");
}
