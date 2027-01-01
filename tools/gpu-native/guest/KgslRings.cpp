/* SPDX-License-Identifier: MIT */
#include "KgslRings.h"

namespace {
/* Mesa's adreno_pm4.xml, freedreno_pm4.h. */
enum : uint32_t {CpThreadControl=0x17,CpWaitForIdle=0x26,CpEventWrite7=0x46,CpMemToMem=0x73,
                 ThreadBr=1,SyncThreads=1u<<31,EventCacheClean=0x31,WriteEnabled=1u<<27,WriteAlwaysOn=3u<<20};
constexpr uint32_t odd(uint32_t v) {v^=v>>16;v^=v>>8;v^=v>>4;return ~0x6996u>>(v&15)&1;}
constexpr uint32_t packet(uint32_t opcode,uint32_t count) {return 0x70000000|count|odd(count)<<15|opcode<<16|odd(opcode)<<23;}
}
static_assert(unsigned(GpuRings::Count)==unsigned(YgRings) && size_t(GpuMaxIbs)<size_t(YgMaxIbs) && sizeof(GpuIb)==sizeof(yg_ib));

IOReturn KgslRings::start(KgslPort *port,GpuSpace *space)
{
    if(!lock_.init())return kIOReturnNoMemory;
    port_=port;space_=space;
    /* Not snooped by the GPU, as KGSL's own page: a snooped target of this event has stopped an A740. */
    IOReturn status=memory_.allocate(Bytes,36,false);
    /* A number from an earlier life of these pages would call jobs done that never ran. */
    if(!status)for(unsigned i=0;i<Count;++i) {__atomic_store_n(done(i),0u,__ATOMIC_RELEASE);push(done(i));}
    if(!status)status=space->reserve(&range_,Bytes);
    if(!status)status=space->mapApart(&range_,memory_);
    if(status)close();
    return status;
}
void KgslRings::close()
{
    stop();
    if(range_.bytes)space_->release(&range_);
    memory_.release();
}
IOReturn KgslRings::restart()
{
    yg_record r{};
    r.op=YgReset;
    const IOReturn status=port_->call(r,nullptr,0);
    if(status)return status;
    GpuHeld held(lock_);
    for(unsigned i=0;i<Count;++i) {rings_[i].base=rings_[i].last;__atomic_store_n(done(i),rings_[i].last,__ATOMIC_RELEASE);push(done(i));}
    current_=Desktop;since_=0;
    __atomic_store_n(&stopped_,false,__ATOMIC_RELEASE);
    return kIOReturnSuccess;
}
bool KgslRings::broken(unsigned ring) const
{
    if(port_->lost() || __atomic_load_n(&port_->shared()->failed[ring],__ATOMIC_ACQUIRE))return true;
    /* The GPU writes ours first. In this order a job that ends now is not taken for a killed one. */
    const uint32_t retired=rings_[ring].base+__atomic_load_n(&port_->shared()->retired[ring],__ATOMIC_ACQUIRE);
    return int32_t(retired-completed(ring))>0;
}
IOReturn KgslRings::submit(unsigned ring,uint32_t,const GpuIb *ibs,unsigned count,uint32_t *seq)
{
    yg_ib list[GpuMaxIbs+1];
    if(count>GpuMaxIbs)return kIOReturnBadArgument;
    for(unsigned i=0;i<count;++i)list[i]={ibs[i].iova,ibs[i].dwords,0};
    return put(ring,list,count,seq);
}
/* The number behind them. */
IOReturn KgslRings::put(unsigned ring,const yg_ib *ibs,unsigned count,uint32_t *seq)
{
    yg_ib list[GpuMaxIbs+1];
    for(unsigned i=0;i<count;++i)list[i]=ibs[i];
    GpuHeld held(lock_);
    if(__atomic_load_n(&stopped_,__ATOMIC_ACQUIRE))return kIOReturnNotReady;
    /* KGSL blocks a caller whose context has 50 waiting. The host has one
     * thread for all four, so it must never come to that. */
    if(pending(ring)>=YgMaxDepth)return kIOReturnBusy;
    const uint32_t next=rings_[ring].last+1;
    const unsigned at=FenceAt+(ring*YgMaxDepth+next%YgMaxDepth)*FenceBytes;
    const uint64_t to=range_.iova+ring*64;
    const uint32_t words[FenceWords]={packet(CpThreadControl,1),ThreadBr|SyncThreads,packet(CpWaitForIdle,0),
        packet(CpEventWrite7,4),EventCacheClean|WriteEnabled,uint32_t(to),uint32_t(to>>32),next};
    auto *ib=reinterpret_cast<volatile uint32_t *>(static_cast<uint8_t *>(memory_.mapping())+at);
    for(unsigned i=0;i<FenceWords;++i)ib[i]=words[i];
    push(byte(at));
    list[count]={range_.iova+at,FenceWords,0};
    yg_record r{};
    r.op=YgSubmit;r.ring=ring;r.seq=next-rings_[ring].base;r.count=count+1;
    // Desktop jobs are independently fenceable. The other three rings
    // may combine adjacent jobs already queued in this one KGSL context.
    r.flags=ring==Desktop ? next : 1;
    const IOReturn status=port_->post(r,list,r.count*sizeof *list);
    if(status)return status;
    *seq=next;
    rings_[ring].turn[next%YgMaxDepth]=++turn_;
    __atomic_store_n(&rings_[ring].last,next,__ATOMIC_RELEASE);
    return kIOReturnSuccess;
}
// Startup only. KGSL may schedule its dispatcher on the CPU running this
// thread. Give it a turn after put() drops the spin lock. Only the second
// clock measurement needs the immediate CPU timestamp. Sub-ms GpuSleepUs
// calls IODelay and cannot yield the CPU.
IOReturn KgslRings::run(const yg_ib &one,const char *phase,unsigned round,uint64_t *sample)
{
    uint32_t seq=0,sleeps=0;
    const uint64_t before=GpuNow();
    IOReturn status=put(Desktop,&one,1,&seq);
    const uint64_t posted=GpuNow();
    const uint64_t deadline=GpuDeadlineAfterNs(UINT64_C(2000000000));
    uint64_t now=posted;
    while(!status) {
        now=GpuNow();
        if(broken(Desktop)) {status=kIOReturnIOError;break;}
        if(now>=deadline) {status=kIOReturnTimeout;break;}
        if(int32_t(completed(Desktop)-seq)>=0) {
            if(sample)*sample=now;
            break;
        }
        if(!sample) {++sleeps;GpuSleepUs(1000);}
    }
#ifndef GPU_HOST_TEST
    const auto *s=port_->shared();
    IOLog("YUDI_GPU_SELFTEST phase=%s round=%u seq=%u complete=%u sleeps=%u post_us=%llu wait_us=%llu head=%llu tail=%llu status=%#x\n",
          phase,round,seq,completed(Desktop),sleeps,GpuAbsToNs(posted-before)/1000,GpuAbsToNs(now-posted)/1000,
          __atomic_load_n(&s->head,__ATOMIC_ACQUIRE),__atomic_load_n(&s->tail,__ATOMIC_ACQUIRE),status);
#else
    (void)phase;(void)round;(void)before;(void)sleeps;
#endif
    return status;
}
IOReturn KgslRings::clocks(uint64_t *gpu,uint64_t *cpu)
{
    const uint64_t to=range_.iova+ClockAt;
    const uint32_t words[]={packet(CpThreadControl,1),ThreadBr|SyncThreads,packet(CpWaitForIdle,0),
        packet(CpEventWrite7,3),EventCacheClean|WriteEnabled|WriteAlwaysOn,uint32_t(to),uint32_t(to>>32)};
    auto *ib=reinterpret_cast<volatile uint32_t *>(byte(OwnIbAt));
    for(unsigned i=0;i<sizeof words/4;++i)ib[i]=words[i];
    push(byte(OwnIbAt));
    const yg_ib one={range_.iova+OwnIbAt,sizeof words/4,0};
    /* The second, for the first may have woken the GPU. */
    if(const IOReturn status=run(one,"warmup",1))return status;
    if(const IOReturn status=run(one,"sample",2,cpu))return status;
    pull(byte(ClockAt));
    *gpu=*reinterpret_cast<volatile uint64_t *>(byte(ClockAt));
    return *gpu?kIOReturnSuccess:kIOReturnUnsupported;
}
IOReturn KgslRings::coherent()
{
    GpuMemory memory;
    GpuRange range;
    IOReturn status=memory.allocate(4*GpuPageSize,36,false);
    if(!status)status=space_->reserve(&range,memory.bytes());
    if(!status)status=space_->map(&range,memory,{ArmSmmu4KRead|ArmSmmu4KWrite,true});
    auto *from=static_cast<volatile uint32_t *>(memory.mapping()),*to=from+GpuPageSize/4;
    for(uint32_t round=1;round<=3 && !status;++round) {
        /* A line apart. The packets go to memory, the words they copy stay where the CPU has them; and it has the old ones of the others. */
        auto *ib=reinterpret_cast<volatile uint32_t *>(byte(OwnIbAt));
        unsigned n=0;
        for(uint32_t i=0;i<ProbeWords;++i) {
            const uint64_t a=range.iova+i*64,b=a+GpuPageSize;
            const uint32_t words[]={packet(CpMemToMem,5),0,uint32_t(b),uint32_t(b>>32),uint32_t(a),uint32_t(a>>32)};
            for(const uint32_t w:words)ib[n++]=w;
        }
        for(unsigned at=0;at<n*4;at+=64)push(byte(OwnIbAt+at));
        uint32_t old=0;
        for(uint32_t i=0;i<ProbeWords;++i) {from[i*16]=round*0x01010101u+i;old|=to[i*16]^(round>1?(round-1)*0x01010101u+i:0);}
        if((status=run({range_.iova+OwnIbAt,n,0},"coherent",round)))break;
        uint32_t wrong=0;
        for(uint32_t i=0;i<ProbeWords;++i)wrong+=to[i*16]!=round*0x01010101u+i;
        if(wrong || old)status=kIOReturnUnsupported;
    }
    if(range.bytes)space_->release(&range);
    memory.release();
    return status;
}
void KgslRings::look()
{
    GpuHeld held(lock_);
    const uint64_t now=GpuNow();
    if(since_ && pending(current_))rings_[current_].used+=now-since_;
    since_=now;
    /* KGSL goes on with the next context after it killed one. Who asks for the
     * current ring in a recovery wants the one to blame, so that stays. */
    for(unsigned ring=0;ring<Count;++ring)if(broken(ring)) {current_=ring;return;}
    if(pending(Desktop)) {current_=Desktop;return;}
    uint64_t first=UINT64_MAX;
    for(unsigned ring=1;ring<Count;++ring)if(pending(ring))
        if(const uint64_t turn=rings_[ring].turn[(completed(ring)+1)%YgMaxDepth];turn<first) {first=turn;current_=ring;}
}
void KgslRings::enter(unsigned ring,uint64_t used) {GpuHeld held(lock_);rings_[ring].used=used;}
uint64_t KgslRings::used(unsigned ring) const {GpuHeld held(lock_);return rings_[ring].used;}
