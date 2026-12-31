// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "shared_scanout.h"

struct lease {
    struct yudi_panel_frame frame;
    int fd;
};

struct display_session {
    int device;
    struct lease front, pending;
    FILE *frames;
    unsigned long flips;
    unsigned long long last_ns,flush_ns;
};

static unsigned long long boot_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_BOOTTIME,&t);
    return (unsigned long long)t.tv_sec*1000000000ULL+t.tv_nsec;
}

static int retire(int device,struct lease *l)
{
    if (l->fd<0) return 0;
    close(l->fd);
    l->fd=-1;
    if (ioctl(device,YUDI_PANEL_RETIRE,&l->frame)) {
        perror("YUDI_PANEL_RETIRE");
        return -1;
    }
    return 0;
}

// A successful NEXT does not retire the displayed frame. If a flip may
// have reached hardware keep both leases until both mixers are disabled.
static int next_frame(struct display_session *s,struct panel *p)
{
    struct lease *l=&s->pending;
    l->fd=ioctl(s->device,YUDI_PANEL_NEXT,&l->frame);
    if (l->fd<0) {
        if (errno==EAGAIN || errno==EINTR) return 0;
        perror("YUDI_PANEL_NEXT");
        return -1;
    }
    unsigned long long start=boot_ns();
    int rc=panel_kms_present(p,l->fd);
    if (rc) {
        if (rc==-1) (void)retire(s->device,l);
        return -1;
    }
    unsigned long long done=boot_ns();
    unsigned old=s->front.fd<0 ? 0 : s->front.frame.serial;
    if (retire(s->device,&s->front)) return -1;
    s->front=*l;
    l->fd=-1;
    const struct yudi_panel_frame *f=&s->front.frame;
    if (fprintf(s->frames,"%llu,%u,panel,0,0,%u,%u,%u,%u,%u,%d,%llu,%u\n",
          done,f->serial,f->index,f->surface_id,f->seed,f->fingerprint,p->fb[0],s->front.fd,start,old)<0)
        return -1;
    if (done-s->flush_ns>=250000000ULL) {
        if (fflush(s->frames)) return -1;
        s->flush_ns=done;
    }
    if (++s->flips<=3 || done-s->last_ns>=5000000000ULL) {
        if (fflush(s->frames)) return -1;
        printf("YUDI_PANEL_FLIP serial=%u slot=%u sid=%u seed=%u fb=%u done_ns=%llu retired=%u flips=%lu\n",
               f->serial,f->index,f->surface_id,f->seed,p->fb[0],done,old,s->flips);
        s->last_ns=done;
    }
    return 1;
}

static int finish_panel(struct display_session *s,struct panel *p)
{
    int rc=panel_kms_blank(p);
    if (!rc) {
        if (retire(s->device,&s->pending)) rc=-1;
        if (retire(s->device,&s->front)) rc=-1;
    }
    // No RETIRE on an ambiguous shutdown. Kernel keeps the slots until
    // this guest exits, even after all userspace handles are gone.
    if (s->pending.fd>=0) close(s->pending.fd);
    if (s->front.fd>=0) close(s->front.fd);
    if (s->device>=0) close(s->device);
    if (s->frames && fclose(s->frames)) rc=-1;
    return rc;
}
