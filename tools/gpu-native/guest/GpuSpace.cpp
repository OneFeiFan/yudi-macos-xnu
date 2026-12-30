/* SPDX-License-Identifier: MIT */
/* Partly from TurnipMetal, Copyright (c) 2026 yzddMr6 and contributors. */
/* The addresses are chosen here, as TurnipMetal's kernel/GpuSpace.cpp does.
 * The tables are KGSL's: every change is a call to the host. */
#include "GpuSpace.h"
#include <string.h>

namespace {
constexpr uint64_t Line=UINT64_C(1)<<32,PoolAlign=UINT64_C(64)<<10;
constexpr uint64_t alignUp(uint64_t v,uint64_t to) {return (v+to-1)&~(to-1);}
uint32_t flagsOf(GpuAccess a) {return (a.permissions&ArmSmmu4KWrite?0:YgReadOnly)|YgCached;}
}

IOReturn GpuSpace::start(KgslPort *port)
{
    if(port_ || !port->shared()->size)return kIOReturnBadArgument;
    if(!lock_.init())return kIOReturnNoMemory;
    port_=port;
    start_=hint_=alignUp(port->shared()->base,PoolAlign);
    end_=port->shared()->base+port->shared()->size;
    return kIOReturnSuccess;
}

size_t GpuSpace::after(uint64_t iova) const
{
    size_t low=0,high=count_;
    while(low<high) {
        const size_t mid=low+(high-low)/2;
        if(ranges_[mid]->iova+ranges_[mid]->bytes<=iova)low=mid+1;else high=mid;
    }
    return low;
}
IOReturn GpuSpace::insert(GpuRange *range,size_t at)
{
    if(count_==capacity_) {
        const size_t capacity=capacity_?2*capacity_:1024;
        GpuRange **wider=IONew(GpuRange *,capacity);
        if(!wider)return kIOReturnNoMemory;
        if(count_)memcpy(wider,ranges_,count_*sizeof *ranges_);
        if(ranges_)IODelete(ranges_,GpuRange *,capacity_);
        ranges_=wider;capacity_=capacity;
    }
    memmove(ranges_+at+1,ranges_+at,(count_-at)*sizeof *ranges_);
    ranges_[at]=range;++count_;
    return kIOReturnSuccess;
}
IOReturn GpuSpace::reserve(GpuRange *range,uint64_t bytes,uint64_t kept)
{
    if(range->bytes || !bytes || bytes%GpuPageSize || bytes>GpuMemoryMaxBytes)return kIOReturnBadArgument;
    GpuHeld held(lock_);
    if(taken_+bytes+kept>end_-start_)return kIOReturnNoResources;
    uint64_t iova=hint_;
    size_t at=after(iova);
    for(;;) {
        if((iova^(iova+bytes-1))>=Line) {iova=alignUp(iova+1,Line);at=after(iova);}
        if(iova>=end_ || bytes>end_-iova)return kIOReturnNoResources;
        if(at==count_ || ranges_[at]->iova>=iova+bytes)break;
        const uint64_t end=alignUp(ranges_[at]->iova+ranges_[at]->bytes,PoolAlign);
        if(end>iova)iova=end;
        ++at;
    }
    const IOReturn status=insert(range,at);
    if(status)return status;
    range->iova=iova;range->bytes=bytes;taken_+=bytes;
    if(iova==hint_)hint_=alignUp(iova+bytes,PoolAlign);
    return kIOReturnSuccess;
}
IOReturn GpuSpace::reserveAt(GpuRange *range,uint64_t iova,uint64_t bytes)
{
    if(range->bytes || !bytes || (iova|bytes)%GpuPageSize || iova<start_ || iova>=end_ || bytes>end_-iova)return kIOReturnBadArgument;
    GpuHeld held(lock_);
    const size_t at=after(iova);
    if(at<count_ && ranges_[at]->iova<iova+bytes)return kIOReturnBusy;
    const IOReturn status=insert(range,at);
    if(!status) {range->iova=iova;range->bytes=bytes;taken_+=bytes;}
    return status;
}
void GpuSpace::release(GpuRange *range)
{
    if(!range->bytes)return;
    unmap(range);
    GpuHeld held(lock_);
    const size_t at=after(range->iova);
    memmove(ranges_+at,ranges_+at+1,(count_-at-1)*sizeof *ranges_);
    --count_;taken_-=range->bytes;
    if(range->iova<hint_)hint_=range->iova&~(PoolAlign-1);
    if(hint_<start_)hint_=start_;
    *range=GpuRange{};
}

/* ---- the host's tables */

/* As many spans to a call as fit. */
IOReturn GpuSpace::send(uint64_t iova,const GpuMemory &memory,uint32_t flags)
{
    yg_span *spans=IONew(yg_span,YgMaxSpans);
    if(!spans)return kIOReturnNoMemory;
    IOReturn status=kIOReturnSuccess;
    const GpuSpan *from=memory.spans(),*const last=from+memory.spanCount();
    for(uint64_t done=0;from<last && !status;) {       /* done: of the span */
        yg_record r{};
        r.op=YgMap;r.iova=iova;r.flags=flags;
        while(r.count<YgMaxSpans && from<last) {
            const uint64_t rest=from->bytes-done,n=rest<uint64_t(YgSpanMax)?rest:uint64_t(YgSpanMax);
            spans[r.count++]={from->physical+done,n};
            r.length+=n;done+=n;
            if(done==from->bytes) {++from;done=0;}
        }
        status=port_->call(r,spans,r.count*sizeof *spans);
        iova+=r.length;
    }
    IODelete(spans,yg_span,YgMaxSpans);
    return status;
}
/* A failure leaves pages the GPU may still reach: nothing is given to it any more. */
IOReturn GpuSpace::cut(uint64_t iova,uint64_t bytes)
{
    yg_record r{};
    r.op=YgUnmap;r.iova=iova;r.length=bytes;
    const IOReturn status=port_->call(r,nullptr,0);
    if(status)dead_=true;
    return status;
}
IOReturn GpuSpace::map(GpuRange *range,const GpuMemory &memory,GpuAccess access)
{
    if(memory.readOnly())access.permissions&=~unsigned(ArmSmmu4KWrite);
    return whole(range,memory,flagsOf(access));
}
IOReturn GpuSpace::mapApart(GpuRange *range,const GpuMemory &memory) {return whole(range,memory,0);}
IOReturn GpuSpace::whole(GpuRange *range,const GpuMemory &memory,uint32_t flags)
{
    if(!memory.wired() || memory.bytes()!=range->bytes || !range->bytes || range->mapped)return kIOReturnBadArgument;
    if(dead_)return kIOReturnNotReady;
    const IOReturn status=send(range->iova,memory,flags);
    if(status) {cut(range->iova,range->bytes);return status;}
    GpuHeld held(lock_);
    range->mapped=true;
    return kIOReturnSuccess;
}
void GpuSpace::unmap(GpuRange *range)
{
    if(!range->mapped)return;
    {
        GpuHeld held(lock_);
        range->mapped=false;
    }
    cut(range->iova,range->bytes);
}

bool GpuSpace::readable(uint32_t owner,uint64_t iova,uint64_t bytes)
{
    GpuHeld held(lock_);
    const size_t at=after(iova);
    if(at==count_)return false;
    const GpuRange &r=*ranges_[at];
    return r.mapped && r.owner==owner && iova>=r.iova && bytes<=r.bytes && iova-r.iova<=r.bytes-bytes;
}
uint32_t GpuSpace::ownerAt(uint64_t iova)
{
    GpuHeld held(lock_);
    const size_t at=after(iova);
    return at<count_ && ranges_[at]->iova<=iova?ranges_[at]->owner:0;
}
