// SPDX-License-Identifier: GPL-3.0-or-later
// The candidate is built only with the paired keyboard + pen reader.
// Use its existing pre-dispatch clock sample and its existing release paths.
#pragma once
#if !YUDI_REC_KEYBOARD || !YUDI_REC_PEN
#error Input resume requires the joint keyboard and pen build
#endif

// EVIOCGMTSLOTS returns the current value for the requested number of
// slots, starting at 0. The REC touch reader only exports slot zero.
// Never start a new click from a snapshot. Keep a drag only when its
// tracking ID is unchanged. Otherwise release at the last committed point.
static inline int yr_touch_snapshot(struct input *in,int touch,int data)
{
    struct input_absinfo slot={0};
    int tracking[2]={ABS_MT_TRACKING_ID,-1};
    in->changed=in->down=in->drop=0;
    in->tracking=-1;
    in->slot=0;
    bool selected=!ioctl(touch,EVIOCGABS(ABS_MT_SLOT),&slot);
    if (selected) in->slot=slot.value;
    if (!in->sent) return 0;
    in->x.value=in->sent_x;
    in->y.value=in->sent_y;
    if (selected && !ioctl(touch,EVIOCGMTSLOTS(sizeof tracking),tracking) &&
        tracking[1]>=0 && tracking[1]==in->sent_tracking) {
        in->down=1;
        in->tracking=tracking[1];
        return 0;
    }
    in->changed=1;
    return emit(in,data);
}

// Keep the original event queue when it has a reliable clock. EVIOCGKEY
// would flush queued key events on this client. Release old keys and reject
// events that could predate the suspend. Preserve complete, fresh taps even
// when they have already been released by the time the reader wakes up.
static inline int yr_keys(struct yk_hotplug *hub,struct pollfd *kbd,int data,int64_t previous)
{
    struct timespec now;
    if (!hub->boot_clock || kbd[YK_DEVICE].fd<0 ||
        (kbd[YK_DEVICE].revents&(POLLERR|POLLHUP|POLLNVAL)) ||
        clock_gettime(CLOCK_MONOTONIC,&now)) return yk_unplug(hub,kbd,data);
    if (yk_release(&hub->keys,data)) return -1;
    hub->keys.dropped=false;
    hub->resume_after_us=((int64_t)now.tv_sec*1000000000+now.tv_nsec+previous)/1000;
    return 0;
}

// Chassis descriptors are session-owned. Keep their identity and the
// BOOTTIME event clock on volume-up. Discard queued stale input to EAGAIN,
// bounded per poll pass. A busy node must not block the other inputs.
static inline int yr_discard(struct input *in,struct pollfd *builtin,int n,int data)
{
    for (int i=0;i<n;++i) {
        unsigned bit=1u<<i;
        if (!(in->discard&bit)) continue;
        builtin[i].revents=0;
        struct input_event events[32];
        for (unsigned j=0;j<4;++j) {
            ssize_t bytes=read(builtin[i].fd,events,sizeof events);
            if (bytes<0 && errno==EINTR) continue;
            if (bytes<0 && errno==EAGAIN) {
                in->discard&=~bit;
                if (i==0 && yr_touch_snapshot(in,builtin[i].fd,data)) return -1;
                break;
            }
            if (bytes<=0 || bytes%(ssize_t)sizeof(*events)) return -1;
        }
    }
    return 0;
}

// Called after poll(), before *any* packet from its ready set is dispatched.
// Never release a gesture for BOOTTIME progress while the host stayed awake.
static inline int yr_resume(struct input *in,struct yk_hotplug *hub,struct yp_reader *pens,
                            struct pollfd *builtin,int n,int data,int ready)
{
    bool check=!hub->sampled || !ready || in->sent || in->down || in->upkey || in->downkey ||
               hub->keys.held || hub->keys.count || pens->active;
    for (int i=0;!check && i<n+ACCESSORY_FDS+PEN_FDS;++i)
        if (builtin[i].revents) check=true;
    int64_t previous=hub->offset_upper;
    if (check && yk_sleep_gap(hub)) {
        struct pollfd *kbd=builtin+n,*pen=kbd+ACCESSORY_FDS;
        // Discard incomplete keyboard reports first, then release regular
        // keys before modifiers. Never continue DATA after a partial write.
        if (hub->dir && yr_keys(hub,kbd,data,previous)) return -1;
        if (pens->dir) {
            for (unsigned i=0;i<YP_COUNT;++i)
                if (yp_remove(pens,pen,i,data)) return -1;
        }
        in->upkey=in->downkey=0;
        memset(in->volume_drop,0,sizeof(in->volume_drop));
#if YUDI_REC_ACCESSIBILITY
        ya11y_cancel(&in->shortcut);
#endif
        in->discard=(1u<<n)-1;
        // Reselect replaced keyboard nodes and reopen pen readers. The
        // existing pen snapshot requires a lift when a tip is still down.
        if (hub->dir && yk_scan(hub,kbd,data)) return -1;
        if (pens->dir && yp_scan(pens,pen,data)) return -1;
    }
    return in->discard ? yr_discard(in,builtin,n,data) : 0;
}
