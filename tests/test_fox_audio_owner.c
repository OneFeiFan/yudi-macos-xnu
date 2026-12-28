// SPDX-License-Identifier: APSL-2.0
// Run the exact host/guest request and owner policy. memfd stands in for
// a Linux page block, never a real device or a recording.
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
#include "linux64_abi.h"

typedef uint64_t fki_u64;
struct fki_region { void *va; fki_u64 pa, size; void *handle; };
static uint64_t yudi_host_free_bytes(void) {abort();}
static int fki_contig_alloc(uint64_t n, struct fki_region *p) {(void)n; (void)p; abort();}
static void fki_contig_free(struct fki_region *p) {(void)p; abort();}
#include "fki_extents.h"

#define smp_load_acquire(p) __atomic_load_n((p), __ATOMIC_ACQUIRE)
#define smp_store_release(p,v) __atomic_store_n((p), (v), __ATOMIC_RELEASE)
#define memzero_explicit(p,n) explicit_bzero((p),(n))
#define YUDI_AUDIO_GUEST 1
static unsigned long linux64_hook = 1;
static unsigned long linux64_call2(enum linux64_call, unsigned long, unsigned long);
#include "audio-state.h"

static struct ra_state first;
static int legacy;
static unsigned long linux64_call2(enum linux64_call call, unsigned long arg, unsigned long tag)
{
    assert((unsigned)call == YUDI_LINUX64_AUDIO && tag == RA_VERSION);
    if (!legacy) ra_host_query(&first, (struct linux64_buf_req *)arg);
    return 0;
}

static int page_file(void)
{
    int fd = memfd_create("synthetic-snd1", MFD_CLOEXEC);
    assert(fd >= 0 && ftruncate(fd, RA_BYTES) == 0);
    return fd;
}

int main(void)
{
    _Static_assert(sizeof(struct ra_offer)==24, "kernel and guest agree");
    struct yudi_ram ram = {0};
    const uint64_t base = 0x80000000ULL, pa = base + 2*YUDI_UNIT;
    char *guest = mmap(NULL, YUDI_UNIT, PROT_READ|PROT_WRITE,
                       MAP_PRIVATE|MAP_ANONYMOUS, -1, 0);
    assert(guest!=MAP_FAILED);
    assert(!ra_reserve(&first, &ram, pa, 1));
    assert(!yudi_ram_insert(&ram,(struct fki_region){guest,base,YUDI_UNIT,(void *)16}));
    assert(!yudi_ram_insert(&ram,(struct fki_region){guest,base+3*YUDI_UNIT,YUDI_UNIT,(void *)16}));
    assert(!ra_reserve(&first,&ram,base,1));
    assert(!ra_reserve(&first,&ram,base+3*YUDI_UNIT,1));
    assert(!ra_reserve(&first,&ram,0,1));
    assert(!ra_reserve(&first,&ram,(1ULL<<48),1));
    assert(!ra_reserve(&first,&ram,pa+16384,1));
    assert(!ra_reserve(&first,&ram,pa,0));
    assert(ra_reserve(&first,&ram,pa,71));
    assert(!ra_reserve(&first,&ram,pa+RA_BYTES,72));
    for (unsigned i=0; i<RA_BYTES; i+=4096)
        assert(!yudi_ram_va(&ram,pa+i,4096));
    puts("owner: split_hole=ok collision=refused host_pages=16 guest_pages=4 alignment=65536");

    struct ra_offer q;
    linux64_hook=0;
    assert(!ra_query(&q) && !q.pa);
    linux64_hook=1; legacy=1;
    assert(!ra_query(&q) && !q.pa);
    legacy=0;
    assert(ra_query(&q) && q.pa==pa && q.generation==71);
    struct linux64_buf_req req = {&q,sizeof(q),0};
    ra_host_query(&first,&req); // no request-side generation/PA input
    assert(!req.result);
    q=(struct ra_offer){RA_VERSION,RA_BYTES,0,0};
    req.len--;
    ra_host_query(&first,&req);
    assert(!req.result && !q.pa);
    req.len++;
    q.bytes--;
    ra_host_query(&first,&req);
    assert(!req.result && !q.pa);
    assert(ra_allow_map(&first,71,RA_BYTES,0,1,0,0));
    assert(!ra_allow_map(&first,70,RA_BYTES,0,1,0,0));
    assert(!ra_allow_map(&first,71,RA_BYTES,1,1,0,0));
    assert(!ra_allow_map(&first,71,RA_BYTES-4096,0,1,0,0));
    assert(!ra_allow_map(&first,71,RA_BYTES,0,0,0,0));
    assert(!ra_allow_map(&first,71,RA_BYTES,0,1,1,0));
    assert(!ra_allow_map(&first,71,RA_BYTES,0,1,0,1));
    puts("owner: no_hook=ok legacy=refused tagged_query=ok short_packet=refused access=shared_readonly");

    int fd=page_file();
    unsigned char *memory=mmap(NULL,RA_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
    const unsigned char *old=mmap(NULL,RA_BYTES,PROT_READ,MAP_SHARED,fd,0);
    assert(memory!=MAP_FAILED && old!=MAP_FAILED);
    memset(memory,0xab,RA_BYTES);
    assert(old[0]==0xab && old[RA_BYTES-1]==0xab);
    assert(ra_retire(&first,memory));
    assert(!ra_retire(&first,memory));
    assert(!ra_query(&q) && !q.pa);
    assert(!ra_allow_map(&first,71,RA_BYTES,0,1,0,0));
    assert(!ra_reserve(&first,&ram,pa,72));
    struct ra_state next={0};
    int newfd=page_file();
    unsigned char *fresh=mmap(NULL,RA_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,newfd,0);
    assert(fresh!=MAP_FAILED && ra_reserve(&next,&ram,pa+RA_BYTES,72));
    assert(!ra_allow_map(&next,71,RA_BYTES,0,1,0,0));
    assert(ra_allow_map(&next,72,RA_BYTES,0,1,0,0));
    memset(fresh,0xee,RA_BYTES);
    for (unsigned i=0; i<RA_BYTES; ++i) assert(!old[i] && fresh[i]==0xee);
    close(fd);
    for (unsigned i=0; i<RA_BYTES; ++i) assert(!old[i]);
    assert(ra_retire(&next,fresh));
    close(newfd);
    assert(!munmap(memory,RA_BYTES) && !munmap((void *)old,RA_BYTES) && !munmap(fresh,RA_BYTES));
    assert(!munmap(guest,YUDI_UNIT));
    puts("owner: old_fd=zero old_vma=zero stale_generation=refused rearm=refused duplicate_withdraw=ok");
    return 0;
}
