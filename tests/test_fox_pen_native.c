// SPDX-License-Identifier: GPL-3.0-or-later
// No physical device access. Exercise the production poll, DATA and tablet
// receiver using synthetic FIFO devices and evdev capability/state fixtures.
#define main display_program
#include "../tools/boot-native/native.c"
#undef main
#include "bridge-pen.h"
#include <assert.h>
#include <stdarg.h>
#include <stdlib.h>

#if YUDI_REC_PEN != 1
#error Enable YUDI_REC_PEN for this replay
#endif

enum { M80, P81, WRONG_BUS, OTHER_SPI, KBD, NODES };
static char dir[]="./pen.XXXXXX";
static struct {
    char path[80];
    ino_t ino;
    int writer;
    bool near, touch;
    unsigned key_reads, axis_reads;
} nodes[NODES];
static struct yp_reader pens;
static struct pollfd fds[ACCESSORY_FDS+PEN_FDS];
static struct pollfd *pf=fds+ACCESSORY_FDS;
#if YUDI_REC_KEYBOARD
static struct yk_hotplug hub;
#endif
static int pair[2], sink[2], short_write;
static unsigned groups;
static struct bridge_pen bridge;
static const struct display_viewport view={0,0,WIDTH,HEIGHT};

static void add(unsigned n, unsigned index)
{
    snprintf(nodes[n].path,sizeof nodes[n].path,"%s/event%u",dir,index);
    assert(!mkfifo(nodes[n].path,0600));
    nodes[n].writer=open(nodes[n].path,O_RDWR|O_NONBLOCK|O_CLOEXEC);
    struct stat st;
    assert(!fstat(nodes[n].writer,&st));
    nodes[n].ino=st.st_ino;
}
static void unplug(unsigned n)
{
    assert(!unlink(nodes[n].path) && !close(nodes[n].writer));
    nodes[n].ino=0;
}
static unsigned index_of(int fd)
{
    struct stat st;
    assert(!fstat(fd,&st));
    for (unsigned n=0;n<NODES;n++) if (nodes[n].ino==st.st_ino) return n;
    abort();
}
static void set(uint8_t *bits, unsigned code) { bits[code/8]|=1u<<(code%8); }
int __wrap_ioctl(int fd, unsigned long req, ...)
{
    va_list a;
    va_start(a,req);
    void *arg=va_arg(a,void *);
    va_end(a);
    unsigned n=index_of(fd);
    if (req==EVIOCGID) {
        uint16_t bus=n==WRONG_BUS ? BUS_VIRTUAL : n==KBD ? BUS_USB : BUS_SPI;
        *(struct input_id *)arg=(struct input_id){.bustype=bus};
    } else if (req==EVIOCGNAME(63)) {
        const char *name=n==OTHER_SPI ? "NVTCapacitiveTouch" :
                         n==P81 ? "NVTCapacitivePenP81c" : "NVTCapacitivePenM80p";
        return snprintf(arg,63,"%s",name)+1;
    } else if (req==EVIOCGBIT(EV_KEY,KEY_MAX/8+1)) {
        if (n==KBD) {set(arg,KEY_A);set(arg,KEY_SPACE);set(arg,KEY_ENTER);}
        else {set(arg,BTN_TOOL_PEN);set(arg,BTN_TOUCH);}
    } else if (req==EVIOCGPROP(INPUT_PROP_MAX/8+1) ||
               req==EVIOCGBIT(EV_ABS,ABS_MAX/8+1) || req==EVIOCGBIT(EV_REL,REL_MAX/8+1)) {
        return 0;
    } else if (req==EVIOCGKEY(KEY_MAX/8+1)) {
        assert(n<=P81);
        nodes[n].key_reads++;
        if (nodes[n].near) set(arg,BTN_TOOL_PEN);
        if (nodes[n].touch) set(arg,BTN_TOUCH);
    } else {
        assert(n<=P81);
        nodes[n].axis_reads++;
        struct input_absinfo *v=arg;
        if (req==EVIOCGABS(ABS_X)) v->maximum=28799;
        else if (req==EVIOCGABS(ABS_Y)) v->maximum=17999;
        else if (req==EVIOCGABS(ABS_TILT_X) || req==EVIOCGABS(ABS_TILT_Y)) {
            v->minimum=-60; v->maximum=60;
        } else if (req==EVIOCGABS(ABS_DISTANCE)) v->maximum=1;
        else if (req==EVIOCGABS(ABS_PRESSURE)) v->maximum=n==M80 ? 8191 : 16383;
        else abort();
    }
    return 0;
}

ssize_t __real_send(int fd,const void *buf,size_t len,int flags);
ssize_t __wrap_send(int fd,const void *buf,size_t len,int flags)
{
    assert(fd==pair[0] && flags==(MSG_NOSIGNAL|MSG_DONTWAIT));
    if (len==112) {
        groups++;
        if (short_write) return __real_send(fd,buf,39,flags);
    } else assert(len==28);
    return __real_send(fd,buf,len,flags);
}
static void quiet(void)
{
    char byte;
    assert(recv(pair[1],&byte,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
    assert(read(sink[0],&byte,1)<0 && errno==EAGAIN);
}
static anland_device_input_t receive(void)
{
    struct data_msg hdr;
    anland_device_input_t ev;
    assert(recv(pair[1],&hdr,sizeof hdr,MSG_DONTWAIT)==(ssize_t)sizeof hdr);
    assert(hdr.type==DATA_MSG_INPUT_EVENT && hdr.size==sizeof ev);
    assert(recv(pair[1],&ev,sizeof ev,MSG_DONTWAIT)==(ssize_t)sizeof ev);
    return ev;
}
static void expect(unsigned n, unsigned flags, bool forwarded)
{
    for (unsigned j=0;j<4;++j) {
        anland_device_input_t ev=receive();
        assert(ev.type==ANLAND_DEVICE_IN_TABLET_TOOL+j);
        assert(ev.tablet_tool.tool_id==n+1);
        if (!j) assert(ev.tablet_tool.device_id==n+1);
        if (j==3) assert(ev.tablet_frame.flags==flags);
        assert(bridge_pen_feed(&bridge,sink[1],&ev,view,groups)==1);
    }
    struct yudi_pen_record r[3];
    assert(read(sink[0],r,sizeof r)==(forwarded ? (ssize_t)sizeof r : -1));
    if (forwarded) {
        assert(r[0].type==YUDI_PEN_TYPE && r[2].type==YUDI_PEN_TYPE);
        assert((r[2].data&YUDI_PEN_TIP)==((flags&TABLET_FLAG_TIP_DOWN) ? YUDI_PEN_TIP : 0));
        assert((r[2].data&YUDI_PEN_IN_RANGE)==
               ((flags&TABLET_FLAG_PROXIMITY) ? YUDI_PEN_IN_RANGE : 0));
    } else assert(errno==EAGAIN);
}
static int dispatch(void)
{
    assert(poll(fds,COUNT(fds),1000)>0);
    bool changed=false;
#if YUDI_REC_KEYBOARD
    changed=(fds[YK_WATCH].revents&POLLIN)!=0;
#endif
    int rc=yp_dispatch(&pens,pf,pair[0],changed);
#if YUDI_REC_KEYBOARD
    if (!rc) assert(!yk_dispatch(&hub,fds,pair[0]));
#endif
    return rc;
}

#define EVT(t,c,v) {.type=(t),.code=(c),.value=(v),.input_event_sec=7}
#define WRITE(n,...) do { \
    const struct input_event a[]={__VA_ARGS__}; \
    assert(write(nodes[n].writer,a,sizeof a)==(ssize_t)sizeof a); \
} while(0)
#define SYNC EVT(EV_SYN,SYN_REPORT,0)
#define TIP (TABLET_FLAG_PROXIMITY|TABLET_FLAG_TIP_DOWN)
#define PRESS EVT(EV_KEY,BTN_TOOL_PEN,1),EVT(EV_KEY,BTN_TOUCH,1)
#define LEAVE EVT(EV_KEY,BTN_TOUCH,0),EVT(EV_KEY,BTN_TOOL_PEN,0)

int main(void)
{
    assert(mkdtemp(dir) && !socketpair(AF_UNIX,SOCK_STREAM,0,pair));
    assert(!pipe2(sink,O_NONBLOCK|O_CLOEXEC));
    add(WRONG_BUS,1); add(OTHER_SPI,2);
    bool shared=false;
#if YUDI_REC_KEYBOARD
    assert(!yk_start(&hub,fds,pair[0],dir));
    shared=fds[YK_WATCH].fd>=0;
    assert(shared);
#endif
    assert(!yp_start(&pens,pf,pair[0],dir,shared));
    assert((pf[YP_WATCH].fd<0)==shared && pf[M80].fd<0 && pf[P81].fd<0);
    add(P81,44); add(M80,32);
#if YUDI_REC_KEYBOARD
    add(KBD,53);
#endif
    assert(!dispatch() && index_of(pf[M80].fd)==M80 && index_of(pf[P81].fd)==P81);
    assert(nodes[M80].axis_reads==6 && nodes[P81].key_reads==1);
    WRITE(M80,PRESS,EVT(EV_ABS,ABS_PRESSURE,8191),EVT(EV_ABS,ABS_Y,17999));
    assert(!dispatch()); quiet(); // incomplete input frames cannot publish
    WRITE(M80,SYNC);
#if YUDI_REC_KEYBOARD
    WRITE(KBD,EVT(EV_KEY,KEY_A,1),EVT(EV_KEY,KEY_A,0),SYNC);
#endif
    assert(!dispatch());
    expect(M80,TIP,true);
    assert(bridge.last.pressure==YUDI_PEN_PRESSURE_MAX);
    assert(bridge.last.x==YUDI_PEN_COORD_MAX && bridge.last.y==YUDI_PEN_COORD_MAX);
#if YUDI_REC_KEYBOARD
    for (int action=0;action<2;action++) {
        anland_device_input_t ev=receive();
        assert(ev.type==ANLAND_DEVICE_IN_KEY && ev.key.keycode==KEY_A && ev.key.action==action);
        assert(!bridge_pen_feed(&bridge,sink[1],&ev,view,groups));
    }
#endif
    WRITE(P81,PRESS,SYNC);
    assert(!dispatch()); quiet(); // shadow tool must not steal the stroke
    nodes[M80].near=nodes[M80].touch=true;
    WRITE(M80,EVT(EV_SYN,SYN_DROPPED,0),LEAVE,SYNC,LEAVE,SYNC);
    assert(!dispatch()); expect(M80,TABLET_FLAG_CANCELED,true); quiet();
    assert(bridge.wait_for_lift==1 && nodes[M80].key_reads==2 && nodes[M80].axis_reads==12);
    WRITE(M80,EVT(EV_ABS,ABS_PRESSURE,6000),SYNC);
    WRITE(P81,EVT(EV_ABS,ABS_PRESSURE,6000),SYNC,LEAVE,SYNC);
    assert(!dispatch()); quiet();
    nodes[M80].near=nodes[M80].touch=false;
    WRITE(M80,LEAVE,SYNC);
    assert(!dispatch()); expect(M80,0,false); assert(!bridge.wait_for_lift);
    WRITE(M80,PRESS,SYNC);
    assert(!dispatch()); expect(M80,TIP,true);
    unplug(M80);
    assert(!dispatch()); expect(M80,TABLET_FLAG_CANCELED,true);
    assert(pf[M80].fd<0 && bridge.wait_for_lift==1);
    add(M80,9);
    assert(!dispatch()); expect(M80,0,false); quiet();
    assert(!bridge.wait_for_lift && nodes[M80].key_reads==3);
    WRITE(P81,PRESS,SYNC);
    assert(!dispatch()); expect(P81,TIP,true);
    assert(!yp_stop(&pens,pf,pair[0]));
    expect(P81,TABLET_FLAG_CANCELED,true); quiet();
    assert(pf[YP_WATCH].fd<0 && pf[M80].fd<0 && pf[P81].fd<0);

    // A transport short write ends the session. No UP or cancel follows a
    // partial record, even during cleanup. The receiver resets on EOF.
    pens=(struct yp_reader){0};
    assert(!yp_start(&pens,pf,pair[0],dir,shared));
    short_write=1;
    WRITE(M80,PRESS,SYNC);
    assert(dispatch()<0 && errno==EIO);
    close_fd(&pair[0]);
    assert(!yp_stop(&pens,pf,pair[0]));
    char tail[112];
    assert(read(pair[1],tail,sizeof tail)==39 && !read(pair[1],tail,sizeof tail));
#if YUDI_REC_KEYBOARD
    yk_close(&fds[YK_WATCH]); yk_close(&fds[YK_DEVICE]);
#endif
    for (unsigned i=0;i<NODES;i++) if (nodes[i].ino) unplug(i);
    assert(!rmdir(dir));
    close(pair[1]); close(sink[0]); close(sink[1]);
    printf("PEN-3 native replay OK: keyboard=%d groups=%u, snapshots, lift, detach, short write\n",
           YUDI_REC_KEYBOARD,groups);
    return 0;
}
