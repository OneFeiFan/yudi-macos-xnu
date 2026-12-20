// SPDX-License-Identifier: GPL-2.0-or-later
// Real v4 MAP and grant logic, memfd heap. No GL, Metal or device.
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <sys/mman.h>
#include <unistd.h>
#include <sys/socket.h>
#include "ring.h"
#include "shared_fd.h"
#include "frame.h"
extern int xr_test_current_fd(void);
static struct xnudrm_range ranges[XR_MAP_MAX/4096];
static uint64_t allocate(struct xr_maps *m,uint64_t type,size_t bytes) {
    struct xnudrm_hdr h={.magic=XNUDRM_MAGIC,.client=41,.op=XNUDRM_MAP,
                         .arg0=type,.arg1=xr_map_size(bytes)};
    assert(!xr_maps_dispatch(m,&h,ranges,sizeof ranges/sizeof ranges[0]));
    assert(h.arg0 && h.payload_len);
    return h.arg0;
}
static void drop(struct xr_maps *m,uint64_t token) {
    struct xnudrm_hdr h={.magic=XNUDRM_MAGIC,.client=41,.op=XNUDRM_UNMAP,.arg0=token};
    assert(!xr_maps_dispatch(m,&h,NULL,0));
    assert(xr_maps_take_fd(m,token,PLANE)<0);
}
int main(void) {
    struct xr_maps *m=xr_maps_open(41,0,1), *other=xr_maps_open(42,0,1);
    assert(m && other);
    uint64_t token=allocate(m,XR_RING_MAP,XR_RING_BYTES);
    struct xr_ring *worker=xr_maps_ring(m);
    struct xr_ring *guest=mmap(NULL,XR_RING_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,xr_maps_ring_fd(m),0);
    assert(guest!=MAP_FAILED && guest!=worker && xr_ring_valid(guest,token));
    struct slot pool[2]={0};
    uint32_t *render[2];
    size_t span=xr_map_size(PLANE);
    int p[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,p));
    for (int i=0;i<2;i++) {
        struct slot *s=pool+i;
        uint64_t t=s->key.token=allocate(m,XR_ALLOCATE_MAP,PLANE);
        s->base=mmap(NULL,span,PROT_READ,MAP_SHARED,xr_test_current_fd(),0);
        assert(s->base!=MAP_FAILED);
        assert(xr_maps_take_fd(other,t,PLANE)<0);
        assert(xr_maps_take_fd(m,t,span+1)<0);
        int fd=xr_maps_take_fd(m,t,PLANE);
        assert(fd>=0 && xr_maps_take_fd(m,t,PLANE)<0);
        assert(!xr_send_descriptor(p[0],fd));
        close(fd);
        fd=xr_receive_descriptor(p[1]);
        assert(fd>=0);
        render[i]=mmap(NULL,span,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
        assert(render[i]!=MAP_FAILED && render[i]!=s->base);
        close(fd);
    }
    close(p[0]); close(p[1]);
    for(unsigned seq=1;seq<=4;seq++){
        unsigned i=(seq-1)%2;
        struct slot *s=&pool[i];
        if(seq>2) {
            assert(!submit(s,seq)); // old image still retained
            assert(released(s));
            assert(!released(s));
        }
        assert(submit(s,seq));
        assert(xr_ring_write(guest,false,&s->key,sizeof s->key));
        struct frame cmd,reply;
        assert(xr_ring_read(worker,false,&cmd,sizeof cmd));
        assert(cmd.token==s->key.token && cmd.serial==seq);
        // Synthetic producer. Every pixel varies with its offset and frame.
        for(unsigned n=0;n<PLANE/4;n++) if(n%(PITCH/4)<WIDTH) render[i][n]=0xff000000u|(seq<<20)|n;
        assert(xr_ring_write(worker,true,&cmd,sizeof cmd));
        assert(xr_ring_read(guest,true,&reply,sizeof reply));
        assert(!complete(s,(struct frame){reply.token,seq-1}));
        assert(!complete(s,(struct frame){pool[1-i].key.token,seq}));
        assert(complete(s,reply) && !complete(s,reply));
        const uint32_t *pixels=s->base;
        for(unsigned n=0;n<PLANE/4;n++) assert(pixels[n]==(n%(PITCH/4)<WIDTH ? (0xff000000u|(seq<<20)|n) : 0));
        if(seq>=2) assert(*(const uint32_t *)pool[1-i].base==(0xff000000u|((seq-1)<<20)));
    }
    assert(atomic_load(&worker->lane[0].producer)==4*sizeof(struct frame));
    assert(atomic_load(&worker->lane[1].producer)==4*sizeof(struct frame));
    for(int i=0;i<2;i++){
        assert(released(pool+i));
        assert(!munmap(render[i],span));
        xr_maps_retired(m,pool[i].key.token);
        assert(!munmap((void *)pool[i].base,span));
        drop(m,pool[i].key.token);
    }
    assert(!munmap(guest,XR_RING_BYTES));
    drop(m,token);
    xr_maps_close(m); xr_maps_close(other);
    printf("MAP model %dx%d RGBA8 bytes=%d mapped=%zu slots=2 frames=4 control=16+16 plane_bytes_on_ring=0\n",WIDTH,HEIGHT,PLANE,span);
}
