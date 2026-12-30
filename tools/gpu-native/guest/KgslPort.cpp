/* SPDX-License-Identifier: MIT */
#include "KgslPort.h"
#include <string.h>

IOReturn KgslPort::start(yg_shared *s,void (*bell)(void *),void *context)
{
    if(!s || s->magic!=YgMagic || s->version!=1)return kIOReturnUnsupported;
    if(!calls_.init() || !lock_.init())return kIOReturnNoMemory;
    s_=s;bell_=bell;context_=context;
    head_=__atomic_load_n(&s->head,__ATOMIC_ACQUIRE);
    ticket_=__atomic_load_n(&s->done,__ATOMIC_ACQUIRE);
    return kIOReturnSuccess;
}
IOReturn KgslPort::put(yg_record &r,const void *tail,size_t bytes,uint64_t *ticket)
{
    const size_t all=(sizeof r+bytes+15)&~size_t(15);
    if(all>YgStreamBytes/2)return kIOReturnBadArgument;
    if(lost())return kIOReturnNotResponding;
    {
        GpuHeld held(lock_);
        if(all>YgStreamBytes-(head_-__atomic_load_n(&s_->tail,__ATOMIC_ACQUIRE)))return kIOReturnBusy;
        r.bytes=uint32_t(all);r.ticket=++ticket_;
        const auto copy=[&](uint64_t at,const void *from,size_t n) {
            const size_t offset=at%YgStreamBytes,first=n<YgStreamBytes-offset?n:YgStreamBytes-offset;
            memcpy(s_->stream+offset,from,first);
            if(n>first)memcpy(s_->stream,static_cast<const uint8_t *>(from)+first,n-first);
        };
        copy(head_,&r,sizeof r);
        if(bytes)copy(head_+sizeof r,tail,bytes);
        head_+=all;
        __atomic_store_n(&s_->head,head_,__ATOMIC_SEQ_CST);
        if(ticket)*ticket=r.ticket;
    }
#ifdef __aarch64__
    __asm__ volatile("dsb st" ::: "memory");           /* what the job reads is out before the host hears of it */
#endif
    /* Either the host sees the new head before it sleeps, or this sees that it does. */
    if(__atomic_load_n(&s_->sleeping,__ATOMIC_SEQ_CST))bell_(context_);
    return kIOReturnSuccess;
}
IOReturn KgslPort::post(yg_record &r,const void *tail,size_t bytes) {return put(r,tail,bytes,nullptr);}
IOReturn KgslPort::call(yg_record &r,const void *tail,size_t bytes)
{
    GpuHeld held(calls_);
    uint64_t ticket=0;
    const uint64_t deadline=GpuDeadlineAfterNs(AnswerNs);
    for(IOReturn status;(status=put(r,tail,bytes,&ticket));) {
        if(status!=kIOReturnBusy || GpuNow()>=deadline)return status==kIOReturnBusy?kIOReturnTimeout:status;
        GpuSleepUs(50);
    }
    for(;;) {
        GpuAssertWait(this,deadline,false);
        if(__atomic_load_n(&s_->done,__ATOMIC_ACQUIRE)>=ticket) {GpuClearWait();GpuBlock();break;}
        if(lost()) {GpuClearWait();GpuBlock();return kIOReturnNotResponding;}
        if(GpuBlock()==GpuWaitTimedOut && __atomic_load_n(&s_->done,__ATOMIC_ACQUIRE)<ticket)return kIOReturnTimeout;
    }
    return __atomic_load_n(&s_->error,__ATOMIC_ACQUIRE)?kIOReturnIOError:kIOReturnSuccess;
}
