// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <linux/dma-buf.h>

// Explicit diagnostics only. Read exactly the imported BGRA buffer while
// its lease is held. This is pre-scaler data, excluding the cursor plane.
static void snapshot(int control,struct display_session *s,struct panel *p)
{
    char request[9];
    if (recv(control,request,sizeof request,MSG_DONTWAIT)!=8 || memcmp(request,"RD",2)) return;
    for (int i=2;i<8;++i)
        if (!((request[i]>='a' && request[i]<='z') || (request[i]>='A' && request[i]<='Z') ||
              (request[i]>='0' && request[i]<='9'))) return;
    char dir[128];
    snprintf(dir,sizeof dir,LIVE "/read-%.6s",request+2);
    int root=open(dir,O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW|O_RDONLY);
    if (root<0) return;
    const struct lease *l=&s->front;
    const size_t bytes=PANEL_SRC_HEIGHT*PANEL_SRC_PITCH;
    struct dma_buf_sync a={.flags=DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ};
    if (l->fd<0 || panel_kms_check(p,p->fb[0]) || fflush(s->frames) ||
        ioctl(l->fd,DMA_BUF_IOCTL_SYNC,&a)) goto out;
    const void *map=mmap(NULL,bytes,PROT_READ,MAP_SHARED,l->fd,0);
    int ok=0;
    if (map!=MAP_FAILED) {
        int raw=openat(root,"pixels",O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
        if (raw>=0) {
            ok=write(raw,map,bytes)==(ssize_t)bytes;
            close(raw);
        }
        munmap((void *)map,bytes);
    }
    a.flags=DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ;
    if (ioctl(l->fd,DMA_BUF_IOCTL_SYNC,&a) || !ok || panel_kms_check(p,p->fb[0])) goto out;
    int meta=openat(root,"meta",O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
    if (meta>=0) {
        int n=dprintf(meta,"source_fd=%d captured\nserial=%u sid=%u seed=%u fp=%08x fb=%u left=%u right=%u\n",
                l->fd,l->frame.serial,l->frame.surface_id,l->frame.seed,l->frame.fingerprint,
                p->fb[0],p->planes[0].id,p->planes[1].id);
        close(meta);
        if (n>0) (void)renameat(root,"meta",root,"done");
    }
out:
    close(root);
}
