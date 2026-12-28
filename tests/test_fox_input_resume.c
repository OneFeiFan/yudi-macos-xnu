// SPDX-License-Identifier: GPL-3.0-or-later
// Replay only synthetic events. No device nodes, names or key logs.
#define _GNU_SOURCE
#include <time.h>
static int awake=1,asleep;
static int replay_clock(clockid_t id,struct timespec *out)
{
    *out=(struct timespec){.tv_sec=awake+(id==CLOCK_BOOTTIME ? asleep : 0)};
    return 0;
}
#define clock_gettime replay_clock
#define main unused_native
#include "../tools/boot-native/native.c"
#undef main
#undef clock_gettime
#include <assert.h>
#include <stdarg.h>

enum { BASE=3, TOTAL=BASE+ACCESSORY_FDS+PEN_FDS };
static struct pollfd ev[TOTAL], *keys=ev+BASE,*pen=ev+BASE+ACCESSORY_FDS;
static int writer[2], chassis[BASE], data[2];
static const char *names[]={"events/event0","events/event1"};
static ino_t inode[2];
static bool tip;
static int tracking=-1,clock_sets,slot_reads;
static bool slot_error;
static struct input in={.x={.maximum=100},.y={.maximum=100},
                        .volume={KEY_VOLUMEUP,KEY_VOLUMEDOWN}};
static struct yk_hotplug hub;
static struct yp_reader tools;

static void add(int i)
{
    assert(!mkfifo(names[i],0600));
    writer[i]=open(names[i],O_RDWR|O_NONBLOCK|O_CLOEXEC);
    struct stat s;
    assert(!fstat(writer[i],&s));
    inode[i]=s.st_ino;
}

static void setbit(uint8_t *v,unsigned bit) {v[bit/8]|=1u<<(bit%8);}
int __wrap_ioctl(int fd,unsigned long key,...)
{
    va_list ap;
    va_start(ap,key);
    void *arg=va_arg(ap,void *);
    va_end(ap);
    if (fd==ev[0].fd) {
        if (key==EVIOCGMTSLOTS(sizeof(int)*2)) {
            int *request=arg;
            ++slot_reads;
            assert(request[0]==ABS_MT_TRACKING_ID);
            if (slot_error) {errno=ENOTTY;return -1;}
            request[1]=tracking;
            return 0;
        }
        assert(key==EVIOCGABS(ABS_MT_SLOT));
        *(struct input_absinfo *)arg=(struct input_absinfo){0};
        return 0;
    }
    struct stat s;
    assert(!fstat(fd,&s));
    bool stylus=s.st_ino==inode[1];
    assert(stylus || s.st_ino==inode[0]);
    if (key==EVIOCSCLOCKID) {
        assert(!stylus && *(int *)arg==CLOCK_BOOTTIME);
        ++clock_sets;
        return 0;
    }
    if (key==EVIOCGID)
        *(struct input_id *)arg=(struct input_id){.bustype=stylus?BUS_SPI:BUS_USB};
    else if (key==EVIOCGNAME(63)) {
        assert(stylus);
        return snprintf(arg,63,"%s",yp_names[0])+1;
    } else if (key==EVIOCGBIT(EV_KEY,KEY_MAX/8+1)) {
        if (stylus) {setbit(arg,BTN_TOUCH);setbit(arg,BTN_TOOL_PEN);}
        else {setbit(arg,KEY_SPACE);setbit(arg,KEY_ENTER);setbit(arg,KEY_A);}
    } else if (key==EVIOCGPROP(INPUT_PROP_MAX/8+1) || key==EVIOCGBIT(EV_ABS,ABS_MAX/8+1) ||
               key==EVIOCGBIT(EV_REL,REL_MAX/8+1)) return 0;
    else if (key==EVIOCGKEY(KEY_MAX/8+1)) {
        assert(stylus);
        if (tip) {setbit(arg,BTN_TOUCH);setbit(arg,BTN_TOOL_PEN);}
    } else {
        assert(stylus);
        struct input_absinfo *axis=arg;
        if (key==EVIOCGABS(ABS_X)) axis->maximum=28799;
        else if (key==EVIOCGABS(ABS_Y)) axis->maximum=17999;
        else if (key==EVIOCGABS(ABS_PRESSURE)) axis->maximum=8191;
        else if (key==EVIOCGABS(ABS_DISTANCE)) axis->maximum=1;
        else {
            assert(key==EVIOCGABS(ABS_TILT_X) || key==EVIOCGABS(ABS_TILT_Y));
            axis->minimum=-60;axis->maximum=60;
        }
    }
    return 0;
}

#define EVT(t,c,v) ((struct input_event){.type=t,.code=c,.value=v,.input_event_sec=awake+asleep})
#define WRITE(i,...) do { \
    struct input_event batch[]={__VA_ARGS__}; \
    assert(write(writer[i],batch,sizeof(batch))==(ssize_t)sizeof(batch)); \
} while(0)
#define SYNC EVT(EV_SYN,SYN_REPORT,0)
#define PRESS EVT(EV_KEY,BTN_TOOL_PEN,1),EVT(EV_KEY,BTN_TOUCH,1)
#define LEAVE EVT(EV_KEY,BTN_TOUCH,0),EVT(EV_KEY,BTN_TOOL_PEN,0)
#define TIP (TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN)

static struct InputEvent take(int type)
{
    struct data_msg header;
    struct InputEvent event;
    assert(recv(data[1],&header,sizeof(header),MSG_DONTWAIT)==sizeof(header));
    assert(header.type==DATA_MSG_INPUT_EVENT && header.size==sizeof(event));
    assert(recv(data[1],&event,sizeof(event),MSG_DONTWAIT)==sizeof(event));
    assert((int)event.type==type);
    return event;
}
static void key(int code,int action)
{
    struct InputEvent e=take(INPUT_TYPE_KEY);
    assert((int)e.key.keycode==code && (int)e.key.action==action);
}
static void frame(unsigned flags)
{
    take(INPUT_TYPE_TABLET_TOOL);take(INPUT_TYPE_TABLET_POSITION);take(INPUT_TYPE_TABLET_TILT);
    assert(take(INPUT_TYPE_TABLET_FRAME).tablet_frame.flags==flags);
}
static void empty(void)
{
    char b;
    assert(recv(data[1],&b,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
}
static int boundary(int ready)
{
#ifdef ORIGINAL
    (void)ready;
    return yk_resume(&hub,data[0]);
#else
    return yr_resume(&in,&hub,&tools,ev,BASE,data[0],ready);
#endif
}
static void accessory(void)
{
    int n=poll(ev,TOTAL,200);
    assert(n>0 && !boundary(n));
    assert(!yp_dispatch(&tools,pen,data[0],keys[YK_WATCH].revents&POLLIN));
    assert(!yk_dispatch(&hub,keys,data[0]));
}
#ifndef ORIGINAL
#define PANEL(t,c,v) assert(!builtin_event(&in,&EVT(t,c,v),0,data[0]))
static void lost_report(void)
{
    PANEL(EV_ABS,ABS_MT_POSITION_X,94);
    PANEL(EV_SYN,SYN_DROPPED,0);
    PANEL(EV_ABS,ABS_MT_TRACKING_ID,-1);
    PANEL(EV_SYN,SYN_REPORT,0);
    // Multiple reports may already be in the current read. None can
    // override the fresh slot snapshot or create a transient click.
    PANEL(EV_ABS,ABS_MT_TRACKING_ID,29);
    PANEL(EV_SYN,SYN_REPORT,0);
    assert(in.discard==1 && !yr_discard(&in,ev,1,data[0]));
    assert(!in.discard);
}

static void held_and_queued(void)
{
    tracking=0; // zero is a valid tracking ID
    PANEL(EV_ABS,ABS_MT_TRACKING_ID,tracking);
    PANEL(EV_ABS,ABS_MT_POSITION_X,40);
    PANEL(EV_SYN,SYN_REPORT,0);
    struct InputEvent touch=take(INPUT_TYPE_TOUCH);
    assert(touch.touch.action==INPUT_ACTION_DOWN);
    WRITE(0,EVT(EV_KEY,KEY_LEFTMETA,1),EVT(EV_KEY,KEY_A,1),SYNC,EVT(EV_KEY,KEY_LEFTSHIFT,1));
    accessory();
    key(KEY_LEFTMETA,INPUT_ACTION_DOWN);
    key(KEY_A,INPUT_ACTION_DOWN);
    // Same inode and descriptor across suspend, with a stale frame, a
    // hardware repeat for the held key, and a complete fresh tap in one read.
    int fd=keys[YK_DEVICE].fd,sets=clock_sets;
    uint64_t owner=hub.keys.owner;
    WRITE(0,EVT(EV_KEY,KEY_X,1),EVT(EV_KEY,KEY_X,0),SYNC);
    asleep+=5;
    WRITE(0,EVT(EV_KEY,KEY_A,2),SYNC,EVT(EV_KEY,KEY_W,1),SYNC,EVT(EV_KEY,KEY_W,0),SYNC);
    accessory();
    assert(keys[YK_DEVICE].fd==fd && hub.keys.owner==owner && sets && clock_sets==sets);
    key(KEY_A,INPUT_ACTION_UP);
    key(KEY_LEFTMETA,INPUT_ACTION_UP);
    key(KEY_W,INPUT_ACTION_DOWN);
    key(KEY_W,INPUT_ACTION_UP);
    assert(!hub.keys.held && !hub.keys.count && in.sent && in.down);
    empty();
    WRITE(0,EVT(EV_KEY,KEY_A,0),EVT(EV_KEY,KEY_LEFTMETA,0),SYNC);
    accessory();empty();
    lost_report();
    assert(in.down && in.sent && in.x.value==40);
    empty();
    PANEL(EV_ABS,ABS_MT_POSITION_X,45);
    PANEL(EV_SYN,SYN_REPORT,0);
    struct InputEvent moved=take(INPUT_TYPE_TOUCH);
    assert(moved.touch.action==INPUT_ACTION_MOVE && moved.touch.y!=touch.touch.y);
    tracking=27;
    lost_report();
    struct InputEvent up=take(INPUT_TYPE_TOUCH);
    assert(up.touch.action==INPUT_ACTION_UP && up.touch.y==moved.touch.y);
    lost_report();
    empty(); // a new finger discovered only in a snapshot cannot begin a click
    PANEL(EV_ABS,ABS_MT_TRACKING_ID,-1);
    PANEL(EV_SYN,SYN_REPORT,0);
    empty();
    PANEL(EV_ABS,ABS_MT_TRACKING_ID,31);
    PANEL(EV_SYN,SYN_REPORT,0);
    assert(take(INPUT_TYPE_TOUCH).touch.action==INPUT_ACTION_DOWN);
    slot_error=true;
    lost_report();
    assert(take(INPUT_TYPE_TOUCH).touch.action==INPUT_ACTION_UP && !in.sent);
    slot_error=false;
    tracking=-1;
    assert(slot_reads>=5);
    empty();
    // With no safe event clock the conservative old generation path remains.
    hub.boot_clock=false;
    asleep+=3;
    assert(!boundary(0) && hub.keys.owner!=owner && clock_sets==sets+1);
    empty();
    puts("wake: same-fd fresh tap kept, stale tap discarded, held repeat suppressed, clock fallback reopened, "
         "slot0 drag kept, replacement and unsupported slot released once");
}
#endif

int main(void)
{
    assert(!mkdir("events",0700));
    assert(!socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,data));
    for (int i=0;i<BASE;++i) {
        int p[2];
        assert(!pipe2(p,O_NONBLOCK|O_CLOEXEC));
        ev[i]=(struct pollfd){p[0],POLLIN,0};
        chassis[i]=p[1];
    }
    add(0);add(1);
    assert(!yk_start(&hub,keys,data[0],"events"));
    assert(!yp_start(&tools,pen,data[0],"events",true));
    assert(!boundary(0));
    WRITE(0,EVT(EV_KEY,KEY_LEFTCTRL,1),EVT(EV_KEY,KEY_A,1),SYNC,EVT(EV_KEY,KEY_B,1));
    WRITE(1,PRESS,SYNC);
    accessory();
    frame(TIP);key(KEY_LEFTCTRL,INPUT_ACTION_DOWN);key(KEY_A,INPUT_ACTION_DOWN);
    assert(hub.keys.count==1 && hub.keys.held==2);
    assert(!builtin_event(&in,&EVT(EV_ABS,ABS_MT_TRACKING_ID,5),0,data[0]));
    assert(!builtin_event(&in,&EVT(EV_ABS,ABS_MT_POSITION_X,35),0,data[0]));
    assert(!builtin_event(&in,&SYNC,0,data[0]));
    struct InputEvent touch=take(INPUT_TYPE_TOUCH);
    assert(touch.touch.action==INPUT_ACTION_DOWN);
    assert(!builtin_event(&in,&EVT(EV_ABS,ABS_MT_POSITION_X,99),0,data[0]));
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEUP,1),1,data[0]));
#if YUDI_REC_ACCESSIBILITY
    in.shortcut.taps=2;
#endif
    awake+=90;
    assert(!boundary(0) && hub.keys.held==2 && tools.active==1 && in.upkey);
    empty(); // long lock screen idle is not a suspend
    // Old ready events, then different evdev clients on wake.
    WRITE(0,EVT(EV_KEY,KEY_B,1),SYNC);
    WRITE(1,EVT(EV_ABS,ABS_PRESSURE,33),SYNC);
    for (int i=0;i<2;++i) {
        assert(!unlink(names[i]) && !close(writer[i]));
        add(i);
    }
    for (int i=0;i<130;++i)
        assert(write(chassis[1],&EVT(EV_KEY,KEY_VOLUMEUP,1),sizeof(struct input_event))==sizeof(struct input_event));
    tip=true;
    asleep=12;
    int n=poll(ev,TOTAL,100);
    assert(n>0 && !boundary(n));
    key(KEY_A,INPUT_ACTION_UP);key(KEY_LEFTCTRL,INPUT_ACTION_UP);
    assert(!hub.keys.count && !hub.keys.held);
#ifdef ORIGINAL
    empty();
    assert(tools.active && in.sent && in.upkey);
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEDOWN,1),2,data[0]) && in.request);
    puts("original: keys released, pen and drag stuck, stale volume-up + volume-down triggered stop");
#else
    frame(TABLET_FLAG_CANCELED);
    struct InputEvent up=take(INPUT_TYPE_TOUCH);
    assert(up.touch.action==INPUT_ACTION_UP && up.touch.y==touch.touch.y);
    assert(!tools.active && !in.sent && !in.upkey && !in.downkey && !in.down && !in.changed);
#if YUDI_REC_ACCESSIBILITY
    assert(!in.shortcut.taps);
#endif
    assert(in.discard==(1u<<1) && !ev[1].revents);
    assert(!boundary(0) && !in.discard && !in.request);
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEDOWN,1),2,data[0]) && !in.request);
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEDOWN,0),2,data[0]));
    held_and_queued();
    WRITE(1,EVT(EV_ABS,ABS_PRESSURE,200),SYNC);
    accessory();empty(); // no synthetic tip while physical pen is still held
    WRITE(1,LEAVE,SYNC,PRESS,SYNC);
    accessory();frame(0);frame(TIP);empty();
    asleep+=1;
    assert(!boundary(0));frame(TABLET_FLAG_CANCELED);empty(); // pen alone, no keyboard
    WRITE(0,EVT(EV_KEY,KEY_A,1),SYNC);
    accessory();key(KEY_A,INPUT_ACTION_DOWN);empty();
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEUP,1),1,data[0]));
    assert(!builtin_event(&in,&EVT(EV_KEY,KEY_VOLUMEDOWN,1),2,data[0]) && in.request);
    assert(!shutdown(data[1],SHUT_RD));
    asleep+=1;
    assert(boundary(0)<0 && hub.keys.broken);
    puts("candidate: ordinary/modifier release ordered, pen cancel/lift, touch committed UP, "
         "idle preserved, stale queue bounded, fresh chord only, transport error stopped");
#endif
    return 0;
}
