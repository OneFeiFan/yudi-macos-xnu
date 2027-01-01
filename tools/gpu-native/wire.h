/* SPDX-License-Identifier: MIT */
/* What the macOS GPU kext asks of the Linux side. One memory region both map:
 * a byte stream of records from the guest, and a page the host answers in.
 * Records are done in order by one host thread, so a job that follows a map
 * finds it. Finished jobs are not reported here: each writes its number to
 * the guest's memory. */
#ifndef YUDI_GPU_WIRE_H
#define YUDI_GPU_WIRE_H
#ifdef __KERNEL__
#include <linux/types.h>
#else
#include <stdint.h>
#endif

enum { YgMagic = 0x59475531, YgRings = 4, YgStreamBytes = 1 << 18, YgPage = 4096 };
enum { YgMaxSpans = 1024, YgMaxIbs = 256, YgMaxDepth = 32, YgSpanMax = 1 << 30 };

enum YgOp {
    YgSubmit = 1,   /* ring, seq, count IBs. No answer. */
    YgMap,          /* iova, bytes, flags, count spans of guest memory. Nothing may be there. */
    YgUnmap,        /* iova, bytes, of whole maps. Done: the GPU reaches none of it. */
    YgReset         /* new contexts, their timestamps begin at 0 */
};
enum { YgReadOnly = 1, YgCached = 2 };       /* Cached: the GPU looks into the CPU's caches */
/* Calls of the guest's kernel into xnu.ko, next to enum linux64_call: the
 * doorbell, and the region's physical address with an int * for the answer. */
enum { YgCallBell = 850, YgCallAttach = 851 };

struct yg_record {
    uint32_t op, bytes;     /* of the whole record, a multiple of 16 */
    uint64_t ticket;
    uint64_t iova, length;
    uint32_t flags, ring, seq, count;
};
struct yg_span { uint64_t physical, bytes; };
struct yg_ib { uint64_t iova; uint32_t dwords, flags; };

struct yg_shared {
    uint32_t magic, version;
    uint64_t base, size;                /* the GPU addresses the guest may use */
    uint32_t chip_id, zero;
    uint64_t gmem_base;
    uint64_t uche_trap_base;
    uint32_t gmem_bytes, highest_bank_bit, ubwc_version, zero2;
    /* written by the guest */
    uint64_t head __attribute__((aligned(64)));
    /* written by the host */
    uint64_t tail __attribute__((aligned(64)));
    uint64_t done;                      /* the newest ticket answered */
    int32_t failed[YgRings];            /* a job the kernel refused, -errno */
    uint32_t retired[YgRings];          /* the newest job KGSL calls done, looked up now and then */
    int32_t error;                      /* of the newest ticket */
    uint32_t sleeping;                  /* the host waits for the doorbell */
    uint32_t lost;
    /* Previously padding. Only the desktop ring exports exact producer
     * fences. Sequence numbers are absolute, not reset-local KGSL times. */
    uint32_t present[64];
    uint8_t stream[YgStreamBytes] __attribute__((aligned(4096)));
};
#endif
