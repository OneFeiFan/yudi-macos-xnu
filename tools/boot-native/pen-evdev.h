// SPDX-License-Identifier: GPL-3.0-or-later
// Recovery-only reader for the two built-in NVT devices. Serialized with
// touch and keyboard on the existing poll loop and Anland DATA stream.
#pragma once
#include "pen-input.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/inotify.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

enum { YP_COUNT=2, YP_WATCH=YP_COUNT, YP_POLL_COUNT=YP_COUNT+1 };
static const char *const yp_names[YP_COUNT]={"NVTCapacitivePenM80p","NVTCapacitivePenP81c"};
struct yp_slot {
    struct yudi_pen pen;
    uint32_t last_ms;
    bool tip, canceled_tip, shadow;
};
struct yp_reader {
    const char *dir;
    struct yp_slot slots[YP_COUNT];
    unsigned active;
    const char *keys; // YP_SIDE_KEYS unless set
    int keys_fd;      // one more than the descriptor, 0 until there is one
};

// The panel does not know the pen's side keys. yudi-bt takes them from the
// Bluetooth link and keeps the ones held in the first byte of this file.
#define YP_SIDE_KEYS "/tmp/yudi-pen-keys"
static inline uint32_t yp_side_keys(struct yp_reader *r)
{
    uint8_t held=0;
    if (!r->keys_fd) {
        int fd=open(r->keys ? r->keys : YP_SIDE_KEYS,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
        if (fd<0) return 0;
        r->keys_fd=fd+1;
    }
    if (pread(r->keys_fd-1,&held,1,0)!=1) return 0;
    return ((held&1) ? TABLET_BUTTON_PRIMARY : 0) | ((held&2) ? TABLET_BUTTON_SECONDARY : 0);
}

static inline void yp_close(struct pollfd *fd)
{
    if (fd->fd>=0) close(fd->fd);
    *fd=(struct pollfd){-1,POLLIN,0};
}

static inline bool yp_key(const uint8_t *bits, unsigned code)
{
    return (bits[code/8] & (1u<<(code%8)))!=0;
}

static inline int yp_model(int fd)
{
    struct input_id id;
    char name[64]={0};
    if (ioctl(fd,EVIOCGID,&id)<0 || id.bustype!=BUS_SPI ||
        ioctl(fd,EVIOCGNAME(sizeof name-1),name)<=0) return -1;
    for (int i=0;i<YP_COUNT;++i) if (!strcmp(name,yp_names[i])) return i;
    return -1;
}

// Query live key state only for the selected SPI pen. Never sample other
// evdev devices, infer proximity from distance, or infer touch from pressure.
static inline int yp_snapshot(int fd, unsigned i, struct yudi_pen *pen)
{
    struct yudi_pen_snapshot s={0};
    uint8_t caps[KEY_MAX/8+1]={0}, held[KEY_MAX/8+1]={0};
    if (ioctl(fd,EVIOCGBIT(EV_KEY,sizeof caps),caps)<0 ||
        !yp_key(caps,BTN_TOOL_PEN) || !yp_key(caps,BTN_TOUCH) ||
        ioctl(fd,EVIOCGABS(ABS_X),&s.x)<0 || ioctl(fd,EVIOCGABS(ABS_Y),&s.y)<0 ||
        ioctl(fd,EVIOCGABS(ABS_PRESSURE),&s.pressure)<0 ||
        ioctl(fd,EVIOCGABS(ABS_TILT_X),&s.tilt_x)<0 || ioctl(fd,EVIOCGABS(ABS_TILT_Y),&s.tilt_y)<0 ||
        ioctl(fd,EVIOCGABS(ABS_DISTANCE),&s.distance)<0 ||
        ioctl(fd,EVIOCGKEY(sizeof held),held)<0) return -1;
    s.proximity=yp_key(held,BTN_TOOL_PEN);
    s.tip=yp_key(held,BTN_TOUCH);
    if (yp_key(held,BTN_STYLUS)) s.buttons|=TABLET_BUTTON_PRIMARY;
    if (yp_key(held,BTN_STYLUS2)) s.buttons|=TABLET_BUTTON_SECONDARY;
    const struct yudi_pen_config config={.name=yp_names[i],.bustype=BUS_SPI,
        .tool_id=i+1,.device_id=i+1,.width=WIDTH,.height=HEIGHT,.rotation=270};
    return yudi_pen_init(pen,&config,&s);
}

// Four independent 20-byte InputEvents with their own DATA headers, one
// stream write. Never resume a truncated group or interleave another input.
static inline int yp_publish(struct yp_reader *r, unsigned i, int data,
                             const struct InputEvent ev[YUDI_PEN_RECORDS])
{
    struct yp_slot *s=&r->slots[i];
    const uint32_t flags=ev[3].tablet_frame.flags;
    bool near=(flags&TABLET_FLAG_PROXIMITY)!=0;
    if (s->shadow || (r->active && r->active!=i+1)) {
        s->shadow=near; // Suppress a duplicate source until it leaves.
        return 0;
    }
    if (!near && !r->active && !s->canceled_tip) return 0;
    struct {struct data_msg hdr; struct InputEvent ev;} wire[YUDI_PEN_RECORDS];
    _Static_assert(sizeof wire==112,"Anland tablet group");
    for (unsigned j=0;j<YUDI_PEN_RECORDS;++j) {
        wire[j].hdr=(struct data_msg){DATA_MSG_INPUT_EVENT,sizeof ev[j]};
        wire[j].ev=ev[j];
    }
    if (near) wire[3].ev.tablet_frame.buttons|=yp_side_keys(r);
    ssize_t n;
    do { n=send(data,wire,sizeof wire,MSG_DONTWAIT|MSG_NOSIGNAL); } while (n<0 && errno==EINTR);
    if (n!=(ssize_t)sizeof wire) {
        if (n>=0) errno=EIO;
        return -1;
    }
    r->active=near ? i+1 : 0;
    s->canceled_tip=(flags&TABLET_FLAG_CANCELED) && s->tip;
    s->tip=(flags&TABLET_FLAG_TIP_DOWN)!=0;
    s->last_ms=ev[3].tablet_frame.time_msec;
    return 0;
}

// After a canceled stroke the bridge requires a fresh lift. PEN-1 suppresses
// normal out-of-range reports until visible, so explicitly acknowledge a
// confirmed lift on that same tool, never on behalf of the other model.
static inline int yp_lift(struct yp_reader *r, unsigned i, int data)
{
    struct yp_slot *s=&r->slots[i];
    if (s->pen.phase!=YUDI_PEN_READY || s->pen.pending.proximity || s->pen.pending.tip) return 0;
    s->shadow=false;
    if (!s->canceled_tip || r->active) return 0;
    struct InputEvent ev[YUDI_PEN_RECORDS];
    yudi_pen_publish(&s->pen,0,s->last_ms,ev);
    return yp_publish(r,i,data,ev);
}

static inline int yp_remove(struct yp_reader *r, struct pollfd *pf, unsigned i, int data)
{
    struct yp_slot *s=&r->slots[i];
    struct InputEvent ev[YUDI_PEN_RECORDS];
    yp_close(&pf[i]);
    int n=yudi_pen_disconnect(&s->pen,s->last_ms,ev);
    return n==YUDI_PEN_RECORDS && data>=0 ? yp_publish(r,i,data,ev) : 0;
}

static inline int yp_scan(struct yp_reader *r, struct pollfd *pf, int data)
{
    if (pf[0].fd>=0 && pf[1].fd>=0) return 0;
    DIR *d=opendir(r->dir);
    if (!d) return 0;
    struct dirent *entry;
    int rc=0;
    while ((entry=readdir(d))) {
        const char *name=entry->d_name;
        if (strncmp(name,"event",5) || !name[5] || name[5+strspn(name+5,"0123456789")]) continue;
        int fd=openat(dirfd(d),name,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
        if (fd<0) continue;
        int i=yp_model(fd);
        if (i<0 || pf[i].fd>=0 || yp_snapshot(fd,(unsigned)i,&r->slots[i].pen)) {
            close(fd);
            continue;
        }
        pf[i]=(struct pollfd){fd,POLLIN,0};
        rc=yp_lift(r,(unsigned)i,data);
        if (rc || (pf[0].fd>=0 && pf[1].fd>=0)) break;
    }
    closedir(d);
    return rc;
}

// Use the keyboard watch when present. A pen-only build watches the same
// directory independently. Neither missing hardware nor missing inotify
// blocks the rest of the desktop.
static inline int yp_start(struct yp_reader *r, struct pollfd *pf, int data,
                           const char *dir, bool shared_watch)
{
    r->dir=dir;
    for (int i=0;i<YP_POLL_COUNT;++i) pf[i]=(struct pollfd){-1,POLLIN,0};
    if (!shared_watch) {
        int fd=inotify_init1(IN_CLOEXEC|IN_NONBLOCK);
        pf[YP_WATCH].fd=fd;
        if (fd>=0 && inotify_add_watch(fd,dir,IN_CREATE|IN_DELETE|IN_MOVED_TO|IN_MOVED_FROM|IN_ATTRIB)<0)
            yp_close(&pf[YP_WATCH]);
    }
    return yp_scan(r,pf,data);
}

static inline int yp_dispatch(struct yp_reader *r, struct pollfd *pf, int data, bool scan)
{
    struct pollfd *watch=&pf[YP_WATCH];
    if (watch->revents&POLLIN) {
        char changes[4096];
        ssize_t n=read(watch->fd,changes,sizeof changes);
        if (n>0) scan=true;
        else if (!n || (errno!=EINTR && errno!=EAGAIN)) yp_close(watch);
    }
    if (watch->revents&(POLLERR|POLLHUP|POLLNVAL)) yp_close(watch);
    for (unsigned i=0;i<YP_COUNT;++i) {
        struct stat st;
        if (pf[i].fd<0) continue;
        bool lost=(pf[i].revents&(POLLERR|POLLHUP|POLLNVAL)) ||
                  (scan && !fstat(pf[i].fd,&st) && !st.st_nlink);
        if (!lost && !(pf[i].revents&POLLIN)) continue;
        struct input_event batch[32];
        ssize_t bytes=lost ? 0 : read(pf[i].fd,batch,sizeof batch);
        if (bytes<0 && (errno==EINTR || errno==EAGAIN)) continue;
        lost=bytes<=0 || bytes%(ssize_t)sizeof batch[0];
        for (ssize_t j=0;!lost && j<bytes/(ssize_t)sizeof batch[0];++j) {
            struct InputEvent ev[YUDI_PEN_RECORDS];
            int n=yudi_pen_feed(&r->slots[i].pen,&batch[j],ev);
            // On RESYNC the drop has drained through SYN_REPORT. Reopen for
            // a fresh snapshot and discard any pre-snapshot buffered tail.
            if (n<0) lost=true;
            else if (n==YUDI_PEN_RECORDS) {
                if (yp_publish(r,i,data,ev)) return -1;
            } else if (batch[j].type==EV_SYN && batch[j].code==SYN_REPORT &&
                       yp_lift(r,i,data)) return -1;
        }
        if (lost) {
            if (yp_remove(r,pf,i,data)) return -1;
            scan=true;
        }
    }
    return scan ? yp_scan(r,pf,data) : 0;
}

static inline int yp_stop(struct yp_reader *r, struct pollfd *pf, int data)
{
    int rc=0;
    for (unsigned i=0;i<YP_COUNT;++i)
        if (yp_remove(r,pf,i,rc ? -1 : data)) rc=-1;
    yp_close(&pf[YP_WATCH]);
    r->dir=NULL;
    return rc;
}
