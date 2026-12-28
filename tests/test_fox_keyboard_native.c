// SPDX-License-Identifier: GPL-3.0-or-later
// Exercise native input selection and the real inotify/poll path without opening
// any hardware. Only ioctl capability queries and /dev/input opens are fixtures.
#define _GNU_SOURCE
#include <time.h>
static int replay_clock(clockid_t id, struct timespec *ts);
#define clock_gettime replay_clock
#define main display_program
#include "../tools/boot-native/native.c"
#undef main
#undef clock_gettime
#include <assert.h>
#include <stdarg.h>
#include <stdlib.h>
#include "anland_device.h"

#if YUDI_REC_KEYBOARD != 1
#error Build this test with -DYUDI_REC_KEYBOARD=1
#endif

enum { VIRTUAL, USB, TOUCH, FAKE, UP, DOWN, BT, DOCK, DEVICES };
static struct {
    struct yk_caps caps;
    const char *name;
    ino_t inode;
    char path[100];
    int writer;
} nodes[DEVICES];
static char dir[]="./accessories.XXXXXX";
static int pair[2];

int __real_open(const char *path, int flags, ...);
int __wrap_open(const char *path, int flags, ...)
{
    unsigned n;
    assert(sscanf(path,"/dev/input/event%u",&n)==1);
    if (n>=DEVICES || !nodes[n].inode) { errno=ENOENT; return -1; }
    return __real_open(nodes[n].path,flags);
}

static int index_of(int fd)
{
    struct stat st;
    assert(!fstat(fd,&st));
    for (int n=0;n<DEVICES;n++) if (nodes[n].inode==st.st_ino) return n;
    abort();
}
int __wrap_ioctl(int fd, unsigned long req, ...)
{
    va_list a;
    va_start(a,req);
    void *arg=va_arg(a,void *);
    va_end(a);
    int n=index_of(fd);
    const struct yk_caps *c=&nodes[n].caps;
    if (req==EVIOCGID) *(struct input_id *)arg=(struct input_id){.bustype=c->bus};
    else if (req==EVIOCGPROP(sizeof c->prop)) memcpy(arg,c->prop,sizeof c->prop);
    else if (req==EVIOCGBIT(EV_KEY,sizeof c->key)) memcpy(arg,c->key,sizeof c->key);
    else if (req==EVIOCGBIT(EV_ABS,sizeof c->abs)) memcpy(arg,c->abs,sizeof c->abs);
    else if (req==EVIOCGBIT(EV_REL,sizeof c->rel)) memcpy(arg,c->rel,sizeof c->rel);
    else if (req==EVIOCGNAME(63)) return snprintf(arg,63,"%s",nodes[n].name)+1;
    else if (req==EVIOCGABS(ABS_MT_TRACKING_ID) || req==EVIOCGABS(ABS_MT_POSITION_X) ||
             req==EVIOCGABS(ABS_MT_POSITION_Y)) {
        assert(n==TOUCH);
        *(struct input_absinfo *)arg=(struct input_absinfo){.maximum=100};
    } else abort();
    return 0;
}
static void set(uint8_t *bits, int code) { bits[code/8]|=1u<<(code%8); }
static void add(int n, uint16_t bus, const char *name)
{
    struct yk_caps *c=&nodes[n].caps;
    *c=(struct yk_caps){.bus=bus};
    if (n==TOUCH) set(c->prop,INPUT_PROP_DIRECT);
    if (n==UP || n==FAKE) set(c->key,KEY_VOLUMEUP);
    else if (n==DOWN) set(c->key,KEY_VOLUMEDOWN);
    else {
        set(c->key,KEY_VOLUMEUP); set(c->key,KEY_VOLUMEDOWN);
        set(c->key,KEY_A); set(c->key,KEY_ENTER); set(c->key,KEY_SPACE);
    }
    if (n==DOCK) {
        set(c->abs,ABS_MT_POSITION_X); set(c->abs,ABS_MT_POSITION_Y);
    }
    nodes[n].name=name;
    snprintf(nodes[n].path,sizeof nodes[n].path,"%s/event%d",dir,n);
    assert(!mkfifo(nodes[n].path,0600));
    nodes[n].writer=__real_open(nodes[n].path,O_RDWR|O_NONBLOCK|O_CLOEXEC);
    struct stat st;
    assert(!fstat(nodes[n].writer,&st));
    nodes[n].inode=st.st_ino;
}
static void remove_node(int n)
{
    assert(!unlink(nodes[n].path));
    assert(!close(nodes[n].writer));
    nodes[n].inode=0;
}
static anland_device_input_t receive(void)
{
    struct data_msg msg;
    anland_device_input_t ev;
    assert(recv(pair[1],&msg,sizeof msg,MSG_DONTWAIT)==(ssize_t)sizeof msg);
    assert(msg.type==DATA_MSG_INPUT_EVENT && msg.size==sizeof ev);
    assert(recv(pair[1],&ev,sizeof ev,MSG_DONTWAIT)==(ssize_t)sizeof ev);
    return ev;
}
static void expect(int code, int action)
{
    anland_device_input_t ev=receive();
    assert(ev.type==ANLAND_DEVICE_IN_KEY && ev.key.action==action && ev.key.keycode==code);
}
static void quiet(void)
{
    char byte;
    assert(recv(pair[1],&byte,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
}
static struct input in;
static void chassis(int index, int type, int code, int value)
{
    struct input_event e={.type=type,.code=code,.value=value};
    assert(!builtin_event(&in,&e,index,pair[0]));
}
static void check_builtin(void)
{
    struct pollfd pf[MAX_KEYS+1];
    for (unsigned i=0;i<COUNT(pf);i++) pf[i]=(struct pollfd){.fd=-1};
    add(VIRTUAL,BUS_VIRTUAL,"touch");
    add(USB,BUS_USB,"keyboard");
    add(TOUCH,BUS_SPI,"nvt");
    add(FAKE,BUS_USB,"gpio-keys");
    add(UP,BUS_HOST,"gpio-keys");
    // USB and virtual inputs advertise both keys. Neither replaces pmic_resin.
    assert(open_input(&in,pf,NULL)<0 && errno==ENODEV);
    for (unsigned i=0;i<COUNT(pf);i++) yk_close(&pf[i]);
    add(DOWN,0,"pmic_resin");
    assert(open_input(&in,pf,NULL)==3);
    assert(index_of(pf[0].fd)==TOUCH && index_of(pf[1].fd)==UP && index_of(pf[2].fd)==DOWN);
    chassis(0,EV_KEY,KEY_VOLUMEUP,1);
    chassis(1,EV_KEY,KEY_VOLUMEDOWN,1);
    chassis(2,EV_KEY,KEY_VOLUMEUP,1);
    chassis(1,EV_KEY,KEY_VOLUMEUP,2);
    assert(!in.upkey && !in.downkey && !in.request);
    chassis(1,EV_KEY,KEY_VOLUMEUP,1);
    chassis(1,EV_SYN,SYN_DROPPED,0);
    chassis(1,EV_KEY,KEY_VOLUMEUP,1);
    chassis(1,EV_SYN,SYN_REPORT,0);
    chassis(2,EV_KEY,KEY_VOLUMEDOWN,1);
    assert(!in.upkey && in.downkey && !in.request);
    chassis(0,EV_ABS,ABS_MT_TRACKING_ID,1);
    chassis(0,EV_ABS,ABS_MT_POSITION_X,100);
    chassis(0,EV_ABS,ABS_MT_POSITION_Y,100);
    chassis(0,EV_SYN,SYN_REPORT,0);
    anland_device_input_t ev=receive();
    assert(ev.type==INPUT_TYPE_TOUCH && ev.touch.action==INPUT_ACTION_DOWN);
    assert(ev.touch.x==WIDTH-1 && ev.touch.y==0);
    chassis(1,EV_KEY,KEY_VOLUMEUP,1);
    assert(in.request && !stopping);
    for (unsigned i=0;i<COUNT(pf);i++) yk_close(&pf[i]);
    remove_node(USB);
    quiet();
}

static struct yk_hotplug hub;
static struct pollfd pf[YK_POLL_COUNT];
static void dispatch(void)
{
    assert(poll(pf,YK_POLL_COUNT,1000)>0);
    assert(!yk_resume(&hub,pair[0]));
    assert(!yk_dispatch(&hub,pf,pair[0]));
}
#define EVT(t,c,v) {.type=(t),.code=(c),.value=(v)}
#define WRITE(n,...) do { \
    const struct input_event a[]={__VA_ARGS__}; \
    assert(write(nodes[n].writer,a,sizeof a)==(ssize_t)sizeof a); \
} while(0)
#define SYNC EVT(EV_SYN,SYN_REPORT,0)
static void check_hotplug(void)
{
    struct yk_hotplug empty={0};
    assert(!yk_start(&empty,pf,pair[0],"./missing-input-directory"));
    assert(pf[YK_WATCH].fd<0 && pf[YK_DEVICE].fd<0);
    assert(!yk_start(&hub,pf,pair[0],dir));
    assert(pf[YK_WATCH].fd>=0 && pf[YK_DEVICE].fd<0);
    add(BT,BUS_BLUETOOTH,"keyboard");
    dispatch();
    uint64_t first=hub.keys.owner;
    assert(first && index_of(pf[YK_DEVICE].fd)==BT);
    WRITE(BT,EVT(EV_KEY,KEY_LEFTSHIFT,1),EVT(EV_KEY,KEY_A,1),SYNC);
    dispatch();
    expect(KEY_LEFTSHIFT,INPUT_ACTION_DOWN); expect(KEY_A,INPUT_ACTION_DOWN);
    // A pending old read and new dock registration in the same poll cycle.
    WRITE(BT,EVT(EV_KEY,KEY_B,1),SYNC);
    add(DOCK,BUS_I2C,"composite");
    dispatch();
    assert(index_of(pf[YK_DEVICE].fd)==DOCK && hub.keys.owner!=first);
    expect(KEY_A,INPUT_ACTION_UP); expect(KEY_LEFTSHIFT,INPUT_ACTION_UP); quiet();
    // FIFO queues survive reopen while the writer is held. Evdev fds do not.
    struct input_event old[2];
    assert(read(nodes[BT].writer,old,sizeof old)==(ssize_t)sizeof old);
    WRITE(DOCK,EVT(EV_KEY,KEY_VOLUMEUP,1),EVT(EV_KEY,KEY_VOLUMEDOWN,1),
          EVT(EV_ABS,ABS_MT_POSITION_X,100),EVT(EV_KEY,KEY_C,1),SYNC);
    dispatch();
    expect(KEY_C,INPUT_ACTION_DOWN); quiet();
    remove_node(DOCK);
    dispatch();
    expect(KEY_C,INPUT_ACTION_UP);
    assert(index_of(pf[YK_DEVICE].fd)==BT && hub.keys.owner!=first);
    WRITE(BT,EVT(EV_KEY,KEY_LEFTCTRL,1),SYNC,EVT(EV_KEY,KEY_A,1));
    dispatch();
    expect(KEY_LEFTCTRL,INPUT_ACTION_DOWN);
    remove_node(BT);
    dispatch();
    expect(KEY_LEFTCTRL,INPUT_ACTION_UP); quiet();
    assert(!hub.keys.owner && pf[YK_DEVICE].fd<0);
    yk_close(&pf[YK_WATCH]);
}

// Clocks advance together during lock-screen idle or user-space stalls.
// Only BOOTTIME advances during an actual suspend. Never change system time.
static long awake=100, asleep=0, delay=0;
static int replay_clock(clockid_t id, struct timespec *ts)
{
    assert(id==CLOCK_BOOTTIME || id==CLOCK_MONOTONIC);
    if (id==CLOCK_BOOTTIME) {awake+=delay;delay=0;}
    *ts=(struct timespec){.tv_sec=awake+(id==CLOCK_BOOTTIME ? asleep : 0)};
    return 0;
}

static bool edges(const int *want, size_t count)
{
    size_t n=0;
    bool ok=true;
    char byte;
    while (recv(pair[1],&byte,1,MSG_DONTWAIT|MSG_PEEK)>0) {
        anland_device_input_t ev=receive();
        int value=ev.key.action==INPUT_ACTION_DOWN ? ev.key.keycode : -ev.key.keycode;
        if (ev.type!=INPUT_TYPE_KEY || n>=count || value!=want[n]) ok=false;
        ++n;
    }
    return ok && n==count;
}

static bool check_wake(void)
{
    add(BT,BUS_BLUETOOTH,"keyboard");
    assert(!yk_start(&hub,pf,pair[0],dir) && hub.keys.owner);
    WRITE(BT,EVT(EV_KEY,KEY_LEFTMETA,1),EVT(EV_KEY,KEY_A,1),SYNC);
    dispatch();
    expect(KEY_LEFTMETA,INPUT_ACTION_DOWN);expect(KEY_A,INPUT_ACTION_DOWN);
    awake+=120;delay=10;
    WRITE(BT,EVT(EV_KEY,KEY_A,2),SYNC,EVT(EV_KEY,KEY_RIGHTSHIFT,1));
    dispatch();
    bool idle=edges(NULL,0);
    // Same open node, no HUP, no SYN_DROPPED. The physical release was lost.
    asleep+=10;
    WRITE(BT,EVT(EV_KEY,KEY_W,1),EVT(EV_KEY,KEY_W,0),SYNC);
    dispatch();
    const int after[]={-KEY_A,-KEY_LEFTMETA,KEY_W,-KEY_W};
    bool wake=edges(after,COUNT(after));
    // The first poll after resume need not contain a keyboard event. An
    // empty poll must release modifiers once, even before the first touch.
    WRITE(BT,EVT(EV_KEY,KEY_RIGHTCTRL,1),SYNC,EVT(EV_KEY,KEY_B,1));
    dispatch();
    expect(KEY_RIGHTCTRL,INPUT_ACTION_DOWN);
    asleep+=2;
    assert(!poll(pf,YK_POLL_COUNT,0));
    assert(!yk_resume(&hub,pair[0]) && !yk_resume(&hub,pair[0]));
    const int idle_release[]={-KEY_RIGHTCTRL};
    bool timeout=edges(idle_release,COUNT(idle_release)) &&
                 !hub.keys.held && !hub.keys.count;
    WRITE(BT,EVT(EV_KEY,KEY_RIGHTCTRL,2),EVT(EV_KEY,KEY_RIGHTCTRL,0),SYNC);
    dispatch();
    timeout=timeout && edges(NULL,0);
    remove_node(BT);
    dispatch();
    (void)edges(NULL,0);

    // IN_MOVED_FROM can retire a node with a nonzero link count. The old
    // descriptor still receives bytes, but it no longer owns an event path.
    add(BT,BUS_BLUETOOTH,"keyboard");
    dispatch();
    WRITE(BT,EVT(EV_KEY,KEY_LEFTCTRL,1),SYNC);
    dispatch();
    expect(KEY_LEFTCTRL,INPUT_ACTION_DOWN);
    char stale[100];
    snprintf(stale,sizeof stale,"%s/retired",dir);
    assert(!rename(nodes[BT].path,stale));
    strcpy(nodes[BT].path,stale);
    WRITE(BT,EVT(EV_KEY,KEY_A,1),SYNC);
    add(DOCK,BUS_BLUETOOTH,"replacement");
    dispatch();
    const int release[]={-KEY_LEFTCTRL};
    bool moved=edges(release,COUNT(release)) &&
               pf[YK_DEVICE].fd>=0 && index_of(pf[YK_DEVICE].fd)==DOCK;
    assert(!yk_unplug(&hub,pf,pair[0]));
    (void)edges(NULL,0);
    yk_close(&pf[YK_WATCH]);
    remove_node(BT);remove_node(DOCK);
    hub=(struct yk_hotplug){0};
    printf("WAKE-1 awake_idle=%d release_before_first_key=%d moved_source=%d\n",idle,wake,moved);
    printf("WAKE-1 idle_poll_release=%d\n",timeout);
    return idle && wake && moved && timeout;
}

int main(int argc, char **argv)
{
    assert(mkdtemp(dir) && !socketpair(AF_UNIX,SOCK_STREAM,0,pair));
    bool wake=check_wake();
    if (argc==1) {
        check_builtin();
        check_hotplug();
    } else assert(argc==2 && !strcmp(argv[1],"--wake"));
    for (int n=0;n<DEVICES;n++) if (nodes[n].inode) remove_node(n);
    assert(!rmdir(dir));
    close(pair[0]); close(pair[1]);
    if (!wake) return 1;
    if (argc==1) puts("KBD-2 native replay OK: split volume, touch, inotify, poll, switch, unplug, DATA");
    return 0;
}
