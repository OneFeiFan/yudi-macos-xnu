/* SPDX-License-Identifier: MIT */
/* Partly from TurnipMetal, Copyright (c) 2026 yzddMr6 and contributors. */
/* In place of TurnipMetal's kernel/GpuCache.cpp, for the hosted kernel: its pages are 16 KiB, each four entries of a table with a granule of
 * 4 KiB. All memory stays write-back, see GpuSpace::mapApart(). */
#include "GpuMemory.h"
#include <kern/cpu_data.h>
#include <mach/vm_param.h>

bool GpuCpuPagesFit()
{
    uint64_t tcr;
    __asm__ volatile("mrs %0, tcr_el1" : "=r"(tcr));
    return PAGE_SIZE%GpuPageSize==0 && ((tcr>>14)&3)==0 && ((tcr>>30)&3)==2;
}

IOReturn GpuCacheMaintain(void *mapping,size_t bytes,GpuCacheOperation op)
{
    const uintptr_t end=uintptr_t(mapping)+bytes;
    if(!mapping || !bytes || (uintptr_t(mapping)|bytes)%GpuPageSize)return kIOReturnBadArgument;
    /* A quarter of a MiB at a time on one CPU: the barrier completes what this one began. */
    for(uintptr_t at=uintptr_t(mapping);at<end;) {
        disable_preemption();
        uint64_t ctr;
        __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
        const size_t line=size_t(4)<<((ctr>>16)&15);
        const uintptr_t stop=end-at>64*GpuPageSize?at+64*GpuPageSize:end;
        __asm__ volatile("dsb sy" ::: "memory");
        for(;at<stop;at+=line) {
            if(op==GpuCacheClean)__asm__ volatile("dc cvac, %0" :: "r"(at) : "memory");
            else __asm__ volatile("dc civac, %0" :: "r"(at) : "memory");       /* never without writing back: others share these pages' lines */
        }
        __asm__ volatile("dsb sy" ::: "memory");
        enable_preemption();
    }
    return kIOReturnSuccess;
}

IOReturn GpuCacheSetWriteCombined(const GpuSpan *,size_t,bool) {return kIOReturnSuccess;}
