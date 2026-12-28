// SPDX-License-Identifier: GPL-3.0-or-later
// The FIFO is only an event source. Model the private buffer of an evdev
// client: events remaining on that reader disappear at the final close.
static unsigned model, queued_at_close, snapshots;
static int no_clock;
#include "input-fixture.c"

extern int __real_close(int);
int __wrap_close(int fd)
{
    if (fd>2 && fd==pen[model].fd) {
        struct input_event event;
        while (read(fd,&event,sizeof event)==sizeof event) ++queued_at_close;
    }
    return __real_close(fd);
}

#define AXIS(code,n) EVT(EV_ABS,code,n)
#define INK PRESS,AXIS(ABS_X,7199),AXIS(ABS_Y,8999),AXIS(ABS_PRESSURE,4096),SYNC
#define DOT INK,LEAVE,SYNC
#define SHORTCUT EVT(EV_KEY,KEY_SPACE,1),EVT(EV_KEY,KEY_LEFTCTRL,1),SYNC, \
                 EVT(EV_KEY,KEY_LEFTCTRL,0),EVT(EV_KEY,KEY_SPACE,0),SYNC

static void chord_report(void)
{
    key(KEY_LEFTCTRL,INPUT_ACTION_DOWN); key(KEY_SPACE,INPUT_ACTION_DOWN);
    key(KEY_SPACE,INPUT_ACTION_UP); key(KEY_LEFTCTRL,INPUT_ACTION_UP);
    assert(!hub.keys.held && !hub.keys.count);
}

#ifndef BEFORE
static void down(void)
{
    assert(take(INPUT_TYPE_TABLET_TOOL).tablet_tool.tool_id==model+1);
    struct InputEvent e=take(INPUT_TYPE_TABLET_POSITION);
    assert(e.tablet_position.x>1439 && e.tablet_position.x<1440 &&
           e.tablet_position.y>1349 && e.tablet_position.y<1350);
    float pressure=e.tablet_position.pressure;
    assert(model ? (pressure>0.249f && pressure<0.251f) :
                   (pressure>0.499f && pressure<0.501f));
    take(INPUT_TYPE_TABLET_TILT);
    e=take(INPUT_TYPE_TABLET_FRAME);
    assert(e.tablet_frame.flags==TIP && e.tablet_frame.time_msec==(awake+asleep)*1000u);
}
#endif

int main(int argc,char **argv)
{
    assert(argc==2 && (!strcmp(argv[1],"0") || !strcmp(argv[1],"1")));
    model=(unsigned)(argv[1][0]-'0');
    assert(!mkdir("events",0700));
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,data));
    for (int j=0;j<BASE;++j) {
        int p[2];
        assert(!pipe2(p,O_NONBLOCK|O_CLOEXEC));
        ev[j]=(struct pollfd){p[0],POLLIN,0};
        chassis[j]=p[1];
    }
    add(0);add(1);
    assert(!yk_start(&hub,keys,data[0],"events"));
    assert(!yp_start(&tools,pen,data[0],"events",true));
    assert(!boundary(0) && pen[model].fd>=0 && snapshots==1);

    // Pen idle before suspend. The entire first new dot is already queued
    // when the REC program gets scheduled. The live key bitmap is neutral.
    asleep+=8*3600;
    WRITE(1,DOT);
    WRITE(0,SHORTCUT);
    accessory();
#ifdef BEFORE
    assert(snapshots==2 && queued_at_close==9);
    chord_report(); empty();
    printf("before: model=%u first dot lost, close discarded %u events, shortcut kept\n",
           model,queued_at_close);
#else
    assert(snapshots==1 && !queued_at_close);
    down(); frame(0); chord_report(); empty();

    // A first live stroke still down at dispatch must not be converted
    // into a pre-suspend hold. The subsequent wake with that same stroke
    // active, however, must still cancel and require lift.
    asleep+=7;
    tip=true;
    WRITE(1,INK);
    accessory(); down(); empty();
    asleep+=7;
    WRITE(1,AXIS(ABS_PRESSURE,4200),SYNC);
    accessory(); frame(TABLET_FLAG_CANCELED); empty();
    assert(!tools.active && snapshots==2);
    WRITE(1,AXIS(ABS_PRESSURE,4300),SYNC);
    accessory(); empty();
    tip=false;
    WRITE(1,LEAVE,SYNC,DOT);
    accessory(); frame(0); down(); frame(0); empty();

    // An old timestamp poisons the queue. Do not reinterpret a fresh
    // coordinate as a continuation of a stale tip-down.
    WRITE(1,INK);
    asleep+=3;
    WRITE(1,AXIS(ABS_X,42),SYNC,LEAVE,SYNC);
    accessory();empty();
    assert(snapshots==3);
    WRITE(1,DOT);
    accessory();down();frame(0);empty();

    // Dropped reports and a pre-suspend partial report do not authorize ink.
    asleep+=3;
    WRITE(1,EVT(EV_SYN,SYN_DROPPED,0),SYNC,DOT);
    accessory();empty();
    assert(snapshots==4);
    WRITE(1,AXIS(ABS_PRESSURE,500));
    accessory();empty();
    asleep+=3;
    WRITE(1,DOT);
    accessory();empty();
    assert(snapshots==5);

    // A node can be renamed while its old inode still has a hard link.
    asleep+=3;
    assert(!rename(names[1],"events/old"));
    WRITE(1,DOT);
    int old=writer[1];
    add(1);
    accessory();empty();
    assert(snapshots==6);
    close(old);
    // Fallback for evdev without a working per-client clock.
    no_clock=true;
    asleep+=3;
    assert(!boundary(0) && snapshots==7);
    asleep+=3;
    WRITE(1,DOT);
    accessory();empty();
    assert(snapshots==8);
    WRITE(1,DOT);
    accessory();down();frame(0);empty();
    printf("after: model=%u first dot + Ctrl+Space, first stroke, held cancel/lift, "
           "stale/drop/partial, replaced inode, no-clock fallback OK\n",model);
#endif
    assert(!yp_stop(&tools,pen,data[0]) && !yk_release(&hub.keys,data[0]));
    empty();
    for (int j=0;j<TOTAL;j++) close_fd(&ev[j].fd);
    for (int j=0;j<BASE;j++) close(chassis[j]);
    for (int j=0;j<2;j++) {close(writer[j]); close(data[j]);}
    return 0;
}
