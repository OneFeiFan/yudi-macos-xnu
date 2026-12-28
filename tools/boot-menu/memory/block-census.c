// SPDX-License-Identifier: MIT
// Aggregate ONLY page flags. No page data, physical addresses, or per-page output.
// This is a sample, not a reservation or an allocator success prediction.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <unistd.h>
#include <time.h>
#include <linux/kernel-page-flags.h>

/* This bounds the address span including holes. yudi 16 GiB reaches 46 GiB. */
enum { PER_MIB=256, LIMIT_MIB=65536 };
#define FLAG(x) (UINT64_C(1) << KPF_##x)
/* Linux 5.10 private flags 32 and 33 (checked in the paired FKI tree). */
#define STATIC_PAGE (FLAG(SLAB)|FLAG(PGTABLE)|FLAG(HWPOISON)|FLAG(UNEVICTABLE)| \
                     FLAG(HUGE)|(UINT64_C(3)<<32))
#define WRITING (FLAG(DIRTY)|FLAG(WRITEBACK))
#ifndef O_CLOEXEC
#error "O_CLOEXEC required"
#endif
struct group {
    unsigned size, free, cache, anon, written, fixed, unknown, partial;
    unsigned sparse, sparse_free;
};
struct counts {
    unsigned missing, free, cache, anon, written, fixed, unknown;
};
static unsigned occupied(struct counts a) {
    return a.cache+a.anon+a.written+a.fixed+a.unknown;
}
static void add(struct counts *a, uint64_t v) {
    if (v&(FLAG(NOPAGE)|FLAG(OFFLINE))) a->missing++;
    else if (v&STATIC_PAGE) a->fixed++;
    else if (v&FLAG(BUDDY)) a->free++;
    else if (!(v&FLAG(LRU))) a->unknown++;
    else if (v&(FLAG(ANON)|FLAG(SWAPBACKED))) a->anon++;
    else if (v&WRITING) a->written++;
    else a->cache++;
}
static void end(struct group *g, struct counts a) {
    if (a.missing) {
        if (a.free+occupied(a)) g->partial++;
        return;
    }
    if (occupied(a) && occupied(a)<=g->size*PER_MIB/100) {
        g->sparse++;
        g->sparse_free+=a.free;
    }
    if (a.fixed) g->fixed++;
    else if (a.unknown) g->unknown++;
    else if (a.anon) g->anon++;
    else if (a.written) g->written++;
    else if (a.cache) g->cache++;
    else g->free++;
}
static long long stamp(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC,&ts)) return -1;
    return (long long)ts.tv_sec*1000+ts.tv_nsec/1000000;
}
static int scan(int fd) {
    struct group g[]={{.size=2},{.size=4},{.size=8},{.size=16},{.size=32},
                      {.size=64},{.size=128},{.size=256},{.size=512}};
    enum { N=sizeof(g)/sizeof(*g) };
    struct counts current[N]={{0}}, total={0};
    uint64_t flags[2048];
    unsigned pages=0;
    long long start=stamp();
    if (start<0) return 3;
    for (;;) {
        ssize_t bytes=read(fd,flags,sizeof(flags));
        if (bytes<0 && errno==EINTR) continue;
        if (bytes<0) { perror("read page flags"); return 4; }
        if (bytes%8) return 6;
        if (pages+bytes/8>LIMIT_MIB*PER_MIB) return 7;
        if (!bytes) break;
        for (ssize_t j=0;j<bytes/8;j++) {
            pages++;
            add(&total,flags[j]);
            for (unsigned i=0;i<N;i++) {
                add(&current[i],flags[j]);
                if ((pages&(g[i].size*PER_MIB-1))==0) {
                    end(&g[i],current[i]);
                    current[i]=(struct counts){0};
                }
            }
        }
    }
    long long finish=stamp();
    if (finish<start || !pages || pages==total.missing) return 5;
    printf("REC_BLOCKS1 elapsed_ms=%lld page_kib=4 present=%u buddy=%u clean_lru_file=%u "
           "dirty_lru_file=%u anon_swap=%u fixed_flag=%u other=%u\n",
           finish-start,pages-total.missing,total.free,total.cache,total.written,
           total.anon,total.fixed,total.unknown);
    for (unsigned i=0;i<N;i++) {
        struct group *r=&g[i];
        if (pages%(r->size*PER_MIB)) {
            current[i].missing++;
            end(r,current[i]);
        }
        printf("REC_BLOCK1 mib=%u buddy=%u clean_lru_file=%u dirty_lru_file=%u "
               "anon_swap=%u fixed_flag=%u other=%u partial=%u sparse=%u sparse_free_kib=%u\n",
               r->size,r->free,r->cache,r->written,r->anon,r->fixed,r->unknown,r->partial,
               r->sparse,r->sparse_free*4);
    }
    return 0;
}
int main(int argc,char **argv) {
    (void)argv;
    if (argc!=1 || sysconf(_SC_PAGESIZE)!=4096) return 2;
    int fd=open("/proc/kpageflags",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return 3;
    int rc=scan(fd);
    close(fd);
    return rc;
}
