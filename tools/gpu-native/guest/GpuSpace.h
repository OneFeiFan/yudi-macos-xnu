/* SPDX-License-Identifier: MIT */
/* Partly from TurnipMetal, Copyright (c) 2026 yzddMr6 and contributors. */
/* TurnipMetal's GpuSpace for a GPU whose page tables Linux keeps. The same
 * interface as kernel/GpuSpace.h, which this directory comes before. */
#ifndef GPU_SPACE_H
#define GPU_SPACE_H
#include "ArmSmmu4KPaged.h"
#include "GpuHardware.h"
#include "GpuMemory.h"
#include "KgslPort.h"

struct GpuRange {
    uint64_t iova=0,bytes=0;
    uint32_t owner=0;
    bool mapped=false,hollow=false;                    /* hollow: never, the core asks */
};
struct GpuAccess {unsigned permissions;bool cached;};

class GpuSpace final {
public:
    GpuSpace()=default;
    GpuSpace(const GpuSpace &)=delete;
    GpuSpace &operator=(const GpuSpace &)=delete;
    IOReturn start(KgslPort *);

    IOReturn reserve(GpuRange *,uint64_t bytes,uint64_t kept=0);
    IOReturn reserveAt(GpuRange *,uint64_t iova,uint64_t bytes);
    IOReturn map(GpuRange *,const GpuMemory &,GpuAccess);
    /* Memory the GPU reaches without a look into the CPU's caches. All other is write-back there and snooped, whatever the access says:
     * macOS keeps one kind of mapping, and no page changes its kind. */
    IOReturn mapApart(GpuRange *,const GpuMemory &);
    /* Sparse memory: this KGSL can only reserve addresses by giving each of their pages a mapping at once, and a write to one that is not bound
     * would kill the context. The driver says that there is none. */
    IOReturn hollow(GpuRange *) {return kIOReturnUnsupported;}
    IOReturn rebind(GpuRange *,const GpuBindRange *,unsigned,const GpuMemory *,GpuAccess) {return kIOReturnUnsupported;}
    void unmap(GpuRange *);
    void release(GpuRange *);
    void settle() {}                                   /* KGSL flushes what changed while the GPU slept */

    bool readable(uint32_t owner,uint64_t iova,uint64_t bytes);
    uint32_t ownerAt(uint64_t iova);
    uint64_t tableBytes() const {return 0;}            /* Linux's */
    size_t rangeCount() const {return count_;}
    const char *hollowWrites() const {return "unsupported";}
    bool dead() const {return dead_;}
private:
    GpuMutex lock_;
    KgslPort *port_=nullptr;
    uint64_t start_=0,end_=0;
    GpuRange **ranges_=nullptr;                        /* by address */
    size_t count_=0,capacity_=0;
    uint64_t taken_=0,hint_=0;
    bool dead_=false;

    size_t after(uint64_t iova) const;
    IOReturn insert(GpuRange *,size_t at);
    IOReturn whole(GpuRange *,const GpuMemory &,uint32_t flags);
    IOReturn send(uint64_t iova,const GpuMemory &,uint32_t flags);
    IOReturn cut(uint64_t iova,uint64_t bytes);
};
#endif
