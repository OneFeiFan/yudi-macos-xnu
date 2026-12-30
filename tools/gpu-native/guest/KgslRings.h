/* SPDX-License-Identifier: MIT */
#ifndef KGSL_RINGS_H
#define KGSL_RINGS_H
#include "GpuSpace.h"

/* The core's four rings are four KGSL contexts. KGSL orders and preempts them:
 * the desktop's comes first, in the middle of another's job too. The other
 * three are equals to it and take turns between jobs, not within one.
 *
 * Every submission ends with an IB of ours that writes its number to memory of
 * ours. KGSL's own timestamps do not say that a job was done: when it kills a
 * context for a hang they jump to the newest one. The host looks at those, and
 * the difference is how a killed ring is known. */
class KgslRings final : public GpuRings {
public:
    IOReturn start(KgslPort *,GpuSpace *);
    /* After a recovery: contexts without a history, and nothing on them. */
    IOReturn restart();
    void close();
    /* Jobs of this ring will never finish: it was killed, or refused one. Any context. */
    bool broken(unsigned ring) const;

    IOReturn submit(unsigned ring,uint32_t context,const GpuIb *ibs,unsigned count,uint32_t *seq) override;
    uint32_t completed(unsigned ring) const override {pull(done(ring));return __atomic_load_n(done(ring),__ATOMIC_ACQUIRE);}
    /* The GPU's counter and mach_absolute_time at one instant, by a job of its own. Threads only, nothing else on the desktop's ring. */
    IOReturn clocks(uint64_t *gpu,uint64_t *cpu);
    /* Whether the GPU really sees what is only in a CPU's cache, and a CPU what the GPU wrote where its cache had something else. There are
     * kernels that say so and are wrong (mesa-for-android-container, tu_device.cc). kIOReturnUnsupported: it is not so. As clocks(). */
    IOReturn coherent();
    void look() override;
    /* The ring the GPU is on by KGSL's rules, or once one is broken, that. */
    unsigned current() const override {return __atomic_load_n(&current_,__ATOMIC_RELAXED);}
    void enter(unsigned ring,uint64_t used) override;
    uint64_t used(unsigned ring) const override;
    void stop() override {__atomic_store_n(&stopped_,true,__ATOMIC_RELEASE);}
    GpuTimes &switches() override {return times_;}
    uint32_t pending(unsigned ring) const {return __atomic_load_n(&rings_[ring].last,__ATOMIC_ACQUIRE)-completed(ring);}
    const GpuRange &fences() const {return range_;}
private:
    enum : unsigned {FenceWords=8,FenceBytes=FenceWords*4,FenceAt=GpuPageSize,Bytes=4*GpuPageSize};
    static_assert(FenceAt+unsigned(Count)*unsigned(YgMaxDepth)*FenceBytes<=Bytes);
    /* base: the number at the context's 0; turn: when each job on it was submitted. */
    struct Ring {uint32_t last=0,base=0;uint64_t used=0,turn[YgMaxDepth]={};};
    KgslPort *port_=nullptr;
    GpuSpace *space_=nullptr;
    GpuMemory memory_;                                 /* the numbers, 64 bytes apart, then the IBs that write them */
    GpuRange range_;
    Ring rings_[Count];
    mutable GpuSpin lock_;
    unsigned current_=Desktop;
    bool stopped_=false;
    uint64_t since_=0,turn_=0;
    GpuTimes times_;
    enum : unsigned {ClockAt=1024,OwnIbAt=2048,ProbeWords=16};     /* on the page of the numbers */
    uint32_t *done(unsigned ring) const {return static_cast<uint32_t *>(memory_.mapping())+ring*16;}
    uint8_t *byte(unsigned at) const {return static_cast<uint8_t *>(memory_.mapping())+at;}
    IOReturn put(unsigned ring,const yg_ib *,unsigned count,uint32_t *seq);
    IOReturn run(const yg_ib &,const char *phase,unsigned round,uint64_t *sample=nullptr);
    /* The GPU does not snoop this memory. A line of 64 bytes, to and from the memory itself. Only the GPU writes the numbers while it runs. */
#ifdef __aarch64__
    static void push(const void *line) {__asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(line) : "memory");}
    static void pull(const void *line) {__asm__ volatile("dc civac, %0\n\tdsb sy" :: "r"(line) : "memory");}
#else
    static void push(const void *) {}
    static void pull(const void *) {}
#endif
};
#endif
