// SPDX-License-Identifier: GPL-2.0-or-later
// Linux test executable only. Provide three real DMA-BUFs in a private
// session, not an XNU mapping. Never opens the live hostcall endpoint.
#define _GNU_SOURCE
#include "ring.h"
#include "shared_fd.h"
#include <assert.h>
#include <linux/dma-heap.h>
#include <linux/dma-buf.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <signal.h>

static pid_t child;
static int grants;
static pthread_t server;
static struct grant {
    struct xr_view view;
    size_t bytes;
    int fd;
    bool bound, dropped;
} pool[3];
static _Atomic unsigned assigned;
static void *serve(void *unused) {
    for (;;) {
        uint64_t req[2];
        ssize_t n=recv(grants,req,sizeof req,MSG_TRUNC);
        if (n<0 && errno==EINTR) continue;
        if (n==0) break;
        assert(n==8 || n==16);
        assert(req[0] && req[0]<=atomic_load(&assigned));
        struct grant *p=&pool[req[0]-1];
        if (n==8) { assert(p->bound); continue; }
        assert(!p->bound && req[1]==p->bytes);
        p->bound=true;
        assert(!xr_send_descriptor(grants,p->fd));
    }
    return NULL;
}
static int allocate(size_t n, void **addr) {
    int heap=open("/dev/dma_heap/system",O_RDONLY|O_CLOEXEC);
    struct dma_heap_allocation_data d={.len=n,.fd_flags=O_CLOEXEC|O_RDWR};
    assert(heap>=0 && !ioctl(heap,DMA_HEAP_IOCTL_ALLOC,&d) && !close(heap));
    *addr=mmap(NULL,n,PROT_READ|PROT_WRITE,MAP_SHARED,d.fd,0);
    assert(*addr!=MAP_FAILED);
    return d.fd;
}
uint32_t xr_guest_connection(void) { return 1; }
bool xr_view_map(uint32_t owner,uint64_t bytes,struct xr_view *v) {
    unsigned i=atomic_load(&assigned);
    if (owner!=1 || i>=3 || !xr_map_size(bytes)) return false;
    struct grant *p=&pool[i];
    p->bytes=bytes;
    p->fd=allocate(xr_map_size(bytes),&p->view.base);
    p->view.token=i+1;
    *v=p->view;
    atomic_store(&assigned,i+1);
    return true;
}
bool xr_view_window(uint32_t owner,uint64_t bytes,struct xr_view *v) { return false; }
bool xr_view_drop(uint32_t owner,struct xr_view *v) {
    assert(owner==1 && v->token && v->token<=atomic_load(&assigned));
    struct grant *p=&pool[v->token-1];
    assert(!p->dropped && p->view.base==v->base);
    p->dropped=true;
    *v=(struct xr_view){0};
    return true;
}
void ring_sync(void *base, bool begin) {
    for (unsigned i=0;i<atomic_load(&assigned);i++) if (pool[i].view.base==base) {
        struct dma_buf_sync s={.flags=DMA_BUF_SYNC_RW|(begin?DMA_BUF_SYNC_START:DMA_BUF_SYNC_END)};
        int rc;
        do rc=ioctl(pool[i].fd,DMA_BUF_IOCTL_SYNC,&s); while(rc<0 && (errno==EINTR || errno==EAGAIN));
        assert(!rc);
        return;
    }
    abort();
}
bool xr_guest_open(struct xr_view *v) {
    const char *ld=getenv("YUDI_M2V_LD"), *lib=getenv("YUDI_M2V_LIB");
    const char *host=getenv("YUDI_TEST_HOST");
    assert(ld && lib && host && getenv("YUDI_TU_WORKER") && !child);
    alarm(35);
    int ring=allocate(XR_RING_BYTES,&v->base);
    struct xr_ring *r=v->base;
    v->token=UINT64_C(0x100000000);
    xr_ring_init(r,v->token);
    atomic_store(&r->facts.generation,1);
    int pair[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair));
    int data=fcntl(ring,F_DUPFD_CLOEXEC,6), ctrl=fcntl(pair[1],F_DUPFD_CLOEXEC,6);
    assert(data>=6 && ctrl>=6);
    char pid[32];
    snprintf(pid,sizeof pid,"%ld",(long)getpid());
    child=fork();
    assert(child>=0);
    if (!child) {
        if (dup2(data,3)!=3 || dup2(ctrl,4)!=4) _exit(2);
        execl(ld,ld,"--library-path",lib,host,"--renderer",pid,"-","-","-",(char *)NULL);
        _exit(3);
    }
    fprintf(stderr,"isolated worker pid=%ld\n",(long)child);
    close(data); close(ctrl); close(ring); close(pair[1]);
    grants=pair[0];
    assert(!pthread_create(&server,NULL,serve,NULL));
    return true;
}
void xr_guest_close(struct xr_view *v) {
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
    assert(!pthread_join(server,NULL) && !close(grants));
    assert(atomic_load(&assigned)==3);
    for (unsigned i=0;i<3;i++) {
        assert(pool[i].bound && pool[i].dropped);
        assert(!munmap(pool[i].view.base,xr_map_size(pool[i].bytes)) && !close(pool[i].fd));
    }
    assert(!munmap(v->base,XR_RING_BYTES));
    *v=(struct xr_view){0};
    puts("isolated ring: worker exited, 3 DMA-BUFs bound and released");
}
