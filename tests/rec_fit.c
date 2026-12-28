// SPDX-License-Identifier: MIT
/* Compile the actual FKI and module functions together. Only model kernel
 * primitives, the state of PFNs and pre-existing allocation returns. */
#include "pre.inc"
#include <stdlib.h>
#define PAGE_SHIFT 12
#define SZ_64M (64UL<<20)
#define PAGE_MASK (~4095UL)
#define MAX_ORDER_NR_PAGES 1024
#define pageblock_nr_pages 512
#define ALIGN(x,a) (((x)+(a)-1)&~((unsigned long)(a)-1))
#define BIT(n) (1UL<<(n))
#define READ_ONCE(v) (v)
#define BUILD_BUG_ON(x) _Static_assert(!(x),"unsupported")
#define EXPORT_SYMBOL(x)
enum {PG_reserved, PG_slab, PG_unevictable, PG_writeback, PG_locked, PG_dirty, PG_lru};
enum {NR_FREE_PAGES,NR_FREE_CMA_PAGES,MIGRATE_MOVABLE=2};
enum {GFP_KERNEL=1, __GFP_NOWARN=2, __GFP_NORETRY=4};
enum {SUCCESS, NO_RANGE, NO_CMA, BUSY_ONCE, ALL_BUSY, PHYS_HOLE, NO_GUARD,
      RACE_GUARD, ABORT, MIXED_ZONE, NON_MOVABLE, SHARED, ALL_REFERENCED,
      COMPOUND, UNCLEAN, POST_GUARD, FIRST_TRY, NOMEM, RACE_CANCEL, SLIDING};
struct page { unsigned char flags, refs, compound, block, zone, bad, taken; };
struct zone { int dummy; };
struct acr_info { unsigned long nr_reclaimed, nr_migrated; };
static struct zone zones[2];
static unsigned long carve_mb, reserve_mb;
static struct page *bank;
static uint64_t base, capacity, target, old, guard, remaining, shape, begin, after;
static unsigned scenario, hot_gets, ranges, hot_puts, issued, released, loans;
static unsigned checked, won, rolled, short_count, strikes;
static int locked, cancelled;
static char *area;
#define PF_PER_M 256UL
#define W (64*PF_PER_M)
#define PAGE_AT(i) (bank+((i)-begin))
#define PG_IN_BANK(p) (begin+(unsigned long)((p)-bank))
static int pfn_valid(unsigned long i) {return i>=begin && i<after && !PAGE_AT(i)->bad;}
static struct page *pfn_to_online_page(unsigned long p) {assert(locked && pfn_valid(p));return PAGE_AT(p);}
static struct page *pfn_to_page(unsigned long p) {assert(pfn_valid(p));return PAGE_AT(p);}
#define page_zone(p) (zones+(p)->zone)
#define page_ref_count(p) ((p)->refs)
#define PageCompound(p) ((p)->compound)
#define get_pageblock_migratetype(p) ((p)->block)
#define page_address(pg) (area+((pg)-bank)*4096)
#define page_to_phys(pg) (PG_IN_BANK(pg)<<PAGE_SHIFT)
#define fatal_signal_pending(t) (cancelled)
static void cond_resched(void) {assert(locked); checked++;}
static void get_online_mems(void) {assert(!locked);locked=1;hot_gets++;}
static void put_online_mems(void) {assert(locked);locked=0;hot_puts++;}
static unsigned long global_zone_page_state(int which) {
    if (which==NR_FREE_CMA_PAGES) return scenario==NO_GUARD ? remaining>>12 : 0;
    return (scenario==RACE_GUARD && loans ? guard-4096 : remaining)>>12;
}
static int alloc_contig_range(unsigned long start, unsigned long end, unsigned mt,
                              unsigned gfp, struct acr_info *info) {
    assert(locked && end-start==W && start%MAX_ORDER_NR_PAGES==0);
    assert(mt==MIGRATE_MOVABLE && (gfp & __GFP_NORETRY));
    assert(start>=begin && end<=after);
    for (unsigned long x=start;x<end;x++) {
        struct page *p=PAGE_AT(x);
        assert(pfn_valid(x) && !p->taken && !p->compound &&
               (!p->refs || p->flags==BIT(PG_lru)) && p->zone==PAGE_AT(start)->zone);
        if (x%pageblock_nr_pages==0) assert(p->block==mt);
        if (p->refs) info->nr_reclaimed++;
    }
    ranges++;
    if (scenario==ALL_BUSY || (scenario==BUSY_ONCE && ranges==1)) return -EBUSY;
    if (scenario==NOMEM) return -ENOMEM;
    if (scenario==SLIDING && ranges==1) assert((start-begin)==(shape+68)*PF_PER_M);
    for (unsigned long x=start;x<end;x++) PAGE_AT(x)->taken=1;
    remaining-=SZ_64M;
    loans++;
    if (scenario==RACE_CANCEL) cancelled=1;
    return 0;
}
static void free_contig_range(unsigned long p, unsigned long pages) {
    assert(locked && pages==W && loans);
    for (unsigned long i=0;i<W;i++) {
        assert(PAGE_AT(p+i)->taken);
        PAGE_AT(p+i)->taken=0;
    }
    remaining+=SZ_64M;loans--;rolled++;
}
static void zero_region(void *p, int val, unsigned long len) {
    assert(!locked && !val && len==SZ_64M);
    struct page *q = bank + (((char *)p-area)>>12);
    assert(q->taken && q[W-1].taken);
    won++;
}
#define memset zero_region
#include "fki_fill.h"
#undef memset
#undef PAGE_MASK
#include "guest-check.inc"

static uint64_t yudi_host_free_bytes(void) {
    if (scenario==POST_GUARD && loans) return guard-M;
    return remaining;
}
static struct fki_region ordinary[64];
static int fki_contig_alloc(uint64_t n, struct fki_region *r) {
    uint64_t off=old;
    unsigned j=issued;
    assert(!hot_gets && !won);
    if (n>=SZ_64M) {
        if (old+n/M>shape) return -ENOMEM;
        if (n==SZ_64M && old+n/M==shape) off+=64;
        old+=n/M;
        for (unsigned long i=off*PF_PER_M; i<(off+n/M)*PF_PER_M; i++)
            bank[i].refs=1;
    } else {
        if (scenario==FIRST_TRY) return -ENOMEM;
        if (n==32*M && short_count<4) off=32*short_count++ - 256ULL;
        else if (n==2*M && short_count<7) {
            off=short_count==6 ? -4ULL : shape+80+2*(short_count-4);
            short_count++;
        } else return -ENOMEM;
    }
    assert(j<64);
    *r=(struct fki_region){area+(j*512ULL)*M, (base+off)*M,n,(void *)(uintptr_t)(8*(j+1))};
    issued++;
    ordinary[j]=*r;
    remaining-=n;
    return 0;
}
static void fki_contig_free(struct fki_region *r) {
    if ((uintptr_t)r->handle<=8*64) {
        unsigned i=(uintptr_t)r->handle/8-1;
        assert(i<issued && ordinary[i].pa==r->pa && ordinary[i].handle);
        ordinary[i].handle=NULL;released++;
    } else {
        struct page *p=r->handle;
        assert(page_to_phys(p)==r->pa && r->size==SZ_64M && loans);
        for (unsigned long i=0;i<W;i++) {assert(p[i].taken);p[i].taken=0;}
        loans--;strikes++;
    }
    remaining+=r->size;
}
int main(int argc,char **argv) {
    assert(argc==3);
    scenario=atoi(argv[1]);capacity=atoi(argv[2]);
    base=33792;
    shape=capacity==16?7616:(capacity==12?5568:3520);
    target=capacity==16?10496:(capacity==12?7616:4416);
    guard=(capacity==16?1984:1536)*M;
    if (scenario==FIRST_TRY) target=shape;
    remaining=(capacity*1024-2048)*M;
    uint64_t initial=remaining;
    begin=base*PF_PER_M;
    after=begin+(shape+4096)*PF_PER_M;
    bank=calloc(after-begin,sizeof(*bank));
    area=mmap(NULL,32768*M,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS|MAP_NORESERVE,-1,0);
    assert(area!=MAP_FAILED && bank);
    for (unsigned long i=0;i<after-begin;i+=pageblock_nr_pages) bank[i].block=MIGRATE_MOVABLE;
    for (unsigned long i=(shape-64)*PF_PER_M; i<after-begin;i+=MAX_ORDER_NR_PAGES) {
        struct page *p=bank+i+3;
        p->refs=1;
        p->flags=BIT(PG_lru);
        if (scenario==NO_RANGE) p->flags=BIT(PG_reserved);
        if (scenario==NO_CMA) bank[i+pageblock_nr_pages].block=4;
        if (scenario==PHYS_HOLE) p->bad=1;
        if (scenario==ABORT) cancelled=1;
        if (scenario==MIXED_ZONE) p->zone=1;
        if (scenario==NON_MOVABLE) bank[i].block=1;
        if (scenario==ALL_REFERENCED) p->flags=0;
        if (scenario==COMPOUND) p->compound=1;
        if (scenario==UNCLEAN) p->flags|=BIT(PG_dirty);
    }
    if (scenario==SLIDING) { bank[(shape-64)*PF_PER_M+3].flags=BIT(PG_locked); bank[(shape+64)*PF_PER_M+3].flags=BIT(PG_locked); }
    if (scenario==SHARED) bank[(shape-64)*PF_PER_M+3].flags=BIT(PG_writeback);
    assert(!yudi_ram_alloc(&ram,BOOT,3072*M,target*M-BOOT,guard));
    assert(old==shape && ram.runs[0].pa==base*M && ram.runs[0].size==512*M);
    assert(hot_gets==hot_puts && !locked && remaining+ram.owned==initial);
    assert(issued-released+loans==ram.nr);
    if (scenario==SUCCESS || scenario==BUSY_ONCE || scenario==SHARED || scenario==SLIDING)
        assert(ram.owned==target*M && won==(target-shape)/64);
    else assert(ram.owned==shape*M && !loans);
    if (scenario==ALL_BUSY) assert(ranges==8);
    if (scenario==NOMEM) assert(ranges==1);
    if (scenario==RACE_GUARD || scenario==RACE_CANCEL) assert(rolled==1 && !won);
    if (scenario==POST_GUARD) assert(strikes==1);
    if (scenario==FIRST_TRY) assert(!hot_gets && !ranges);
    if (scenario==SUCCESS) assert(!ram.gaps && ranges==won);
    check_layout();
    printf("sku=%lu before=%lu target=%lu final=%llu runs=%u holes=%u tries=%u\n",
           capacity,shape,target,(unsigned long long)(ram.owned/M),ram.nr,ram.gaps,ranges);
    yudi_ram_release(&ram); yudi_ram_release(&ram);
    assert(issued==released && strikes==won && !loans && remaining==initial);
    free(bank);
    assert(!munmap(area,32768*M));
    return 0;
}
