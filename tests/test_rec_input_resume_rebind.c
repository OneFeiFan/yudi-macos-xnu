// SPDX-License-Identifier: GPL-3.0-or-later
// Real poll/inotify and DATA. FIFO writers model two generations sharing
// the same evdev path; neither disconnects until after the comparison.
#include "day.c"
#include <stdlib.h>
#include "bridge-pen.h"

extern int hid_flags(const struct yudi_pen_record *);
static struct bridge_pen bridge;
static int sink[2];
enum { PEN_PRESSED=YUDI_PEN_TIP|YUDI_PEN_IN_RANGE };
static void routed(unsigned flags,int expected) {
    const struct display_viewport v={0,0,2880,1800};
    for (unsigned i=0; i<4; ++i) {
        struct InputEvent e=take(INPUT_TYPE_TABLET_TOOL+i);
        anland_device_input_t a;
        _Static_assert(sizeof(a)==sizeof(e), "Anland size");
        if (!i) assert(e.tablet_tool.tool_id==model+1);
        if (i==3) assert(e.tablet_frame.flags==flags);
        memcpy(&a,&e,sizeof(a));
        assert(bridge_pen_feed(&bridge,sink[1],&a,v,awake*1000.)==1);
    }
    struct yudi_pen_record msg[3];
    ssize_t n=read(sink[0],msg,sizeof msg);
    if (expected<0) assert(n==-1 && errno==EAGAIN);
    else assert(n==sizeof msg && hid_flags(msg)==expected);
}

int main(int argc,char **argv) {
    assert(argc==4);
    model=atoi(argv[1]); no_clock=atoi(argv[2]);
    bool held=atoi(argv[3]);
    assert(model<2 && !mkdir("events",0700));
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,data));
    assert(!pipe2(sink,O_NONBLOCK|O_CLOEXEC));
    for (int j=0;j<BASE;++j) ev[j]=(struct pollfd){-1,POLLIN,0};
    add(0);add(1);
    assert(!yk_start(&hub,keys,data[0],"events"));
    assert(keys[YK_WATCH].fd>=0);
    assert(!yp_start(&tools,pen,data[0],"events",true));
    assert(!boundary(0) && pen[model].fd>=0 && snapshots==1);
    tip=true;
    WRITE(1,INK);
    WRITE(0,EVT(EV_KEY,KEY_LEFTMETA,1),SYNC);
    accessory(); routed(TIP,PEN_PRESSED); key(KEY_LEFTMETA,INPUT_ACTION_DOWN); empty();

    // An unrelated notification must not cancel a live stroke or Meta.
    ++awake;
    assert(!chmod(names[0],0640));
    accessory(); empty();
    assert(hub.keys.held==1 && snapshots==1 && tools.active==model+1);

    // The old reader still has a link, is readable and never signals HUP.
    assert(!rename(names[1],"events/old"));
    WRITE(1,AXIS(ABS_PRESSURE,777),SYNC);
    int old=writer[1];
    struct stat st; assert(!fstat(old,&st) && st.st_nlink==1);
    add(1);
    assert(st.st_ino!=inode[1]);
    tip=held;
    ++awake;
    accessory();
#ifdef OLD_READER
    routed(TIP,PEN_PRESSED);
    assert(snapshots==1 && tools.active==model+1 && !queued_at_close);
    // Existing refreshes perpetuate the old tip beyond the guest timeout.
    for (int i=1; i<=4; ++i) {
        struct yudi_pen_record msg[3];
        assert(bridge_pen_tick(&bridge,sink[1],(awake+i)*1000.)==1);
        assert(read(sink[0],msg,sizeof msg)==sizeof msg && hid_flags(msg)==PEN_PRESSED);
    }
    printf("baseline model=%u old reader sent stale pressure; four HID refreshes still pressed\n",model);
#else
    routed(TABLET_FLAG_CANCELED,0);
    assert(snapshots==2 && !tools.active && queued_at_close==2 && hub.keys.held==1);
    if (held) {
        assert(bridge.wait_for_lift==model+1);
        WRITE(1,AXIS(ABS_PRESSURE,333),SYNC);
        accessory();empty();
        tip=false;
        WRITE(1,LEAVE,SYNC);
        accessory();
    }
    routed(0,-1); empty();
    assert(!bridge.wait_for_lift && !hid_flags(NULL));
    ++awake;
    WRITE(1,DOT);
    WRITE(0,EVT(EV_KEY,KEY_LEFTMETA,0),SYNC);
    accessory(); routed(TIP,PEN_PRESSED); routed(0,0);
    key(KEY_LEFTMETA,INPUT_ACTION_UP);empty();
    assert(!hub.keys.held && !tools.active && !bridge.active && !hid_flags(NULL));
    printf("fixed model=%u fallback=%d held=%d discarded=2 released=1 dot=1 Meta=balanced\n",model,no_clock,held);
#endif
    assert(!yp_stop(&tools,pen,data[0]) && !yk_release(&hub.keys,data[0]));
    close(old);
    for (int j=0;j<TOTAL;j++) close_fd(&ev[j].fd);
    for (int j=0;j<2;j++) {close(writer[j]); close(data[j]); close(sink[j]);}
    return 0;
}
