// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "shared_scanout.h"
#include <linux/sync_file.h>

static int producer_status(int fd)
{
    struct sync_file_info info={0};
    if (ioctl(fd,SYNC_IOC_FILE_INFO,&info)) return -1;
    return info.status;
}

struct lease {
    struct yudi_panel_frame frame;
    int fd;
};

struct display_session {
    int device;
    struct lease front, pending;
    struct { int fd; uint32_t fb,sid; } bank[YUDI_PANEL_BANKS];
    unsigned long long acquired_ns;
    unsigned long hits, misses, evicted, events, watchdog;
    FILE *frames;
    unsigned long flips, fenced, outstanding, waited, refused;
    unsigned long async, slow, early, damaged, stale;
    unsigned long long deadline_ns; // of the queued flip, see flip_overdue()
    uint32_t slow_serial;
    int sync_disabled, parked;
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
    // The registration owns the fd. Only release scanout permission.
    l->fd=-1;
    if (ioctl(device,YUDI_PANEL_RETIRE,&l->frame)) {
        perror("YUDI_PANEL_RETIRE");
        return -1;
    }
    return 0;
}

static int sleep_frame(struct display_session *s,struct panel *p,struct yc_plane *cursor)
{
    if (s->pending.fd>=0 || s->front.fd<0) {
        errno=EPROTO;
        return panel_kms_error("sleep-lease",-1);
    }
    if (cursor->visible && yc_submit(cursor,p,0,0,0,0,0))
        return panel_kms_error("sleep-cursor",-1);
    cursor->visible=false;
    cursor->seen=0;
    uint32_t fb=p->fb[0];
    if (panel_kms_suspend(p)) return -1;
    if (retire(s->device,&s->front) || fflush(s->frames)) return -1;
    printf("YUDI_PANEL_SLEEP serial=%u sid=%u fb=%u done_ns=%llu flips=%lu\n",
           s->front.frame.serial,s->front.frame.surface_id,fb,boot_ns(),s->flips);
    return 0;
}

// Hand the acquired frame to KMS. With a modeset, and once the driver has
// refused a fence, KMS cannot wait for the producer. The frame is parked then
// and the owner's poll loop comes back when its fence signals. A slow GPU job
// delays this one frame, it never ends the display or blocks the input.
static int submit_frame(struct display_session *s,struct panel *p,int acquire)
{
    struct lease *l=&s->pending;
    const struct yudi_panel_frame *f=&l->frame;
    unsigned b=f->bank;
    int async=p->scanning,rc;
    s->parked=0;
    if (p->fb[1]) // prepared before its fence was refused
        rc=commit_planes(p,1,0,(struct transaction){.flip=p->fb[1],.nonblock=1}) ? -2 : 0;
    else rc=panel_kms_queue_sync(p,l->fd,s->bank[b].fb,acquire);
    if (rc==-3 && acquire>=0) {
        fprintf(stderr,"YUDI_PANEL_FENCE rejected=%d serial=%u\n",errno,f->serial);
        ++s->refused;
        ++s->waited;
        s->sync_disabled=1;
        if (!producer_status(acquire)) { s->parked=1; return 1; }
        rc=commit_planes(p,1,0,(struct transaction){.flip=p->fb[1],.nonblock=1}) ? -2 : 0;
    } else if (!rc && acquire>=0) ++s->fenced;
    if (rc) {
        if (rc==-1) {
            if (!f->hit) close(l->fd);
            (void)retire(s->device,l);
        }
        return -1;
    }
    s->deadline_ns=boot_ns()+1000000000ULL;
    if (async) ++s->async;
    if (f->hit) ++s->hits;
    else {
        s->bank[b].fd=l->fd;
        s->bank[b].fb=p->fb[1];
        s->bank[b].sid=f->surface_id;
        ++s->misses;
    }
    return 1;
}

// The fence of a parked frame has signaled.
static int resume_frame(struct display_session *s,struct panel *p)
{
    return producer_status(s->pending.frame.acquire_fd) ? submit_frame(s,p,-1) : 1;
}

// What the poll loop has to watch while a frame is pending.
static int pending_fd(const struct display_session *s,const struct panel *p)
{
    if (s->pending.fd<0) return -1;
    return s->parked ? s->pending.frame.acquire_fd : p->fd;
}

// A queued flip may take as long as its producer does. Only one that is
// still out a second after the GPU has finished is a failure of KMS.
static int flip_overdue(struct display_session *s,unsigned long long now)
{
    const struct yudi_panel_frame *f=&s->pending.frame;
    if (s->pending.fd<0 || now<=s->deadline_ns) return 0;
    if (f->producer && !producer_status(f->acquire_fd)) {
        s->deadline_ns=now+1000000000ULL;
        if (s->slow_serial!=f->serial) {
            s->slow_serial=f->serial;
            ++s->slow;
            fprintf(stderr,"YUDI_PANEL_SLOW serial=%u producer=%u parked=%d\n",f->serial,f->producer,s->parked);
        }
        return 0;
    }
    if (s->parked) return 0; // signaled just now, the poll resumes it
    fprintf(stderr,"YUDI_PANEL_KMS_ERROR stage=flip-timeout serial=%u\n",f->serial);
    return 1;
}

// A successful NEXT does not retire the displayed frame. If a flip may
// have reached hardware keep both leases until both mixers are disabled.
static int next_frame(struct display_session *s,struct panel *p,struct yc_plane *cursor)
{
    struct lease *l=&s->pending;
    if (l->fd>=0) { errno=EBUSY; return -1; }
    int fd=ioctl(s->device,YUDI_PANEL_NEXT,&l->frame);
    if (fd<0) {
        if (errno==EAGAIN || errno==EINTR) return 0;
        if (errno==ENODATA) return sleep_frame(s,p,cursor);
        // The slot is READY again. The watchdog asks twice a second.
        if (errno==ESTALE && ++s->stale<=10) {
            fprintf(stderr,"YUDI_PANEL_STALE tries=%lu\n",s->stale);
            return 0;
        }
        perror("YUDI_PANEL_NEXT");
        return -1;
    }
    s->stale=0;
    s->acquired_ns=boot_ns();
    const struct yudi_panel_frame *f=&l->frame;
    if (f->bank>=YUDI_PANEL_BANKS || f->hit>1 || (f->invalidate>>YUDI_PANEL_BANKS) ||
        (f->hit && (fd || f->invalidate)) ||
        (s->front.fd>=0 && (f->bank==s->front.frame.bank ||
                            (f->invalidate&(1U<<s->front.frame.bank))))) {
        if (!f->hit) close(fd);
        errno=EPROTO;
        return -1;
    }
    l->fd=f->hit ? s->bank[f->bank].fd : fd;
    for (unsigned i=0; i<YUDI_PANEL_BANKS; ++i) if (f->invalidate&(1U<<i)) {
        if (!s->bank[i].fb || s->bank[i].fb==p->fb[0] ||
            ioctl(p->fd,DRM_IOCTL_MODE_RMFB,&s->bank[i].fb)) return -1;
        close(s->bank[i].fd);
        s->bank[i].fb=0;
        ++s->evicted;
    }
    unsigned b=f->bank;
    if (!!f->hit!=!!s->bank[b].fb || (f->hit && f->surface_id!=s->bank[b].sid)) {
        errno=EPROTO;
        return -1;
    }
    int acquire=f->acquire_fd;
    if ((acquire>=0)!=!!f->producer) { errno=EPROTO;return -1; }
    if (acquire>=0) {
        int state=producer_status(acquire);
        if (!state) ++s->outstanding;
        // A modeset is blocking. Wait this one producer locally, then
        // keep native fences enabled for the subsequent nonblocking flips.
        if (s->sync_disabled || !p->scanning) {
            ++s->waited;
            if (!state) {
                s->parked=1;
                s->deadline_ns=s->acquired_ns+1000000000ULL;
                return 1;
            }
            acquire=-1;
        } else if (state<0) acquire=-1; // nothing to wait for, complete_frame() tells
    }
    return submit_frame(s,p,acquire);
}

static int complete_frame(struct display_session *s,struct panel *p)
{
    struct lease *l=&s->pending;
    unsigned long long start=s->acquired_ns;
    int first=!p->fb[0];
    if (l->fd<0 || panel_kms_complete(p,first)) return -1;
    unsigned long long done=boot_ns();
    if (l->frame.producer) {
        int state=producer_status(l->frame.acquire_fd);
        close(l->frame.acquire_fd);
        if (state<=0) {
            // KMS gave up on the fence, or the GPU lost the job. The old
            // front has left the panel all the same. The guest looks for the
            // GPU's own write before it gives this surface to a new one.
            if (state) ++s->damaged;
            else ++s->early;
            fprintf(stderr,"YUDI_PANEL_UNFINISHED serial=%u state=%d\n",l->frame.serial,state);
        } else if (ioctl(s->device,YUDI_PANEL_CHECK,&l->frame)) {
            fprintf(stderr,"YUDI_PANEL_KMS_ERROR stage=producer serial=%u state=%d\n",l->frame.serial,state);
            return -1;
        }
    }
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
    ++s->flips;
    if (first && s->flips>1)
        printf("YUDI_PANEL_WAKE serial=%u sid=%u fb=%u done_ns=%llu flips=%lu\n",
               f->serial,f->surface_id,p->fb[0],done,s->flips);
    if (first || s->flips<=3 || done-s->last_ns>=5000000000ULL) {
        if (fflush(s->frames)) return -1;
        printf("YUDI_PANEL_FENCE armed=%lu outstanding=%lu waited=%lu rejected=%lu slow=%lu early=%lu damaged=%lu\n",
               s->fenced,s->outstanding,s->waited,s->refused,s->slow,s->early,s->damaged);
        printf("YUDI_PANEL_CACHE hit=%lu miss=%lu evicted=%lu events=%lu rescue=%lu async=%lu\n",
               s->hits,s->misses,s->evicted,s->events,s->watchdog,s->async);
        printf("YUDI_PANEL_FLIP serial=%u slot=%u sid=%u seed=%u fb=%u done_ns=%llu retired=%u flips=%lu\n",
               f->serial,f->index,f->surface_id,f->seed,p->fb[0],done,old,s->flips);
        s->last_ns=done;
    }
    return 1;
}

static int finish_panel(struct display_session *s,struct panel *p)
{
    uint32_t front=p->fb[0], pending=p->fb[1];
    int rc=panel_kms_blank(p);
    if (!rc) {
        if (retire(s->device,&s->pending)) rc=-1;
        if (retire(s->device,&s->front)) rc=-1;
    }
    // On an uncertain disable, leave FB removal to DRM file close and
    // never release a lease that might still be scanned.
    for (unsigned i=0; i<YUDI_PANEL_BANKS; ++i) if (s->bank[i].fb) {
        uint32_t fb=s->bank[i].fb;
        if (!rc && fb!=front && fb!=pending && ioctl(p->fd,DRM_IOCTL_MODE_RMFB,&fb)) rc=-1;
        close(s->bank[i].fd);
    }
    if (s->device>=0) close(s->device);
    if (s->frames && fclose(s->frames)) rc=-1;
    return rc;
}
