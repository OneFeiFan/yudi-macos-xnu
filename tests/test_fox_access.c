// SPDX-License-Identifier: GPL-3.0-or-later
// No device descriptors or guest text. Time and GPIO packets are synthetic.
#define _GNU_SOURCE
#define main display_main
#include "../tools/boot-native/native.c"
#undef main
#include <assert.h>
#include <stdarg.h>

static int64_t boot=10000000, suspended;
static int fail_clock, send_mode, sends;
static struct input in;
static struct yk_keyboard physical;
static int channel;

int __wrap_ioctl(int fd, unsigned long cmd, ...)
{
    assert(fd==42 && cmd==EVIOCSCLOCKID);
    va_list ap;
    va_start(ap,cmd);
    assert(*va_arg(ap,const int *)==CLOCK_BOOTTIME);
    va_end(ap);
    return fail_clock ? -1 : 0;
}
int __wrap_clock_gettime(clockid_t clock,struct timespec *ts)
{
    int64_t t=boot-(clock==CLOCK_MONOTONIC?suspended:0);
    ts->tv_sec=t/1000000;
    ts->tv_nsec=(t%1000000)*1000;
    return 0;
}
ssize_t __real_send(int,const void *,size_t,int);
ssize_t __wrap_send(int fd,const void *buf,size_t n,int flags)
{
    assert(n==6*(sizeof(struct data_msg)+sizeof(struct InputEvent)));
    assert(fd==channel && flags==(MSG_NOSIGNAL|MSG_DONTWAIT));
    ++sends;
    if (send_mode==1) {errno=EAGAIN;return -1;}
    if (send_mode==2) return n-1;
    if (send_mode==3) {send_mode=0;errno=EINTR;return -1;}
    return __real_send(fd,buf,n,flags);
}
static void start(void)
{
    physical=(struct yk_keyboard){0};
    in=(struct input){.volume={KEY_VOLUMEUP,KEY_VOLUMEDOWN}};
    in.shortcut.earliest=boot;
    in.shortcut.clocked=true;
    sends=send_mode=0;
}
static void raw(int index,int type,int code,int value,int64_t age)
{
    struct input_event e={.type=type,.code=code,.value=value};
    e.input_event_sec=(boot-age)/1000000;
    e.input_event_usec=(boot-age)%1000000;
    assert(!builtin_event(&in,&e,index,channel));
}
static int flush(bool busy)
{
    return ya11y_flush(&in.shortcut,&physical,channel,busy || in.request || in.downkey || in.down);
}
static void up(int v)
{
    boot+=90000;
    raw(1,EV_KEY,KEY_VOLUMEUP,v,0);
    raw(1,EV_SYN,SYN_REPORT,0,0);
}
static void tap(void)
{
    up(1);assert(!flush(false));
    up(0);assert(!flush(false));
}
static void three(void){tap();tap();tap();}
void accessibility(int fd)
{
    channel=fd;
    start();
    fail_clock=1;ya11y_open(&in.shortcut,42);
    three();assert(!sends);
    fail_clock=0;
    start();in.shortcut.earliest=0;
    three();assert(!sends);
    start();tap();tap();assert(!sends);
    boot+=600000;tap();assert(!sends);
    start();tap();tap();up(1);boot+=400000;up(0);assert(!flush(false) && !sends);
    start();tap();tap();up(1);up(2);up(0);assert(!flush(false) && !sends);
    start();tap();tap();up(1);
    raw(1,EV_SYN,SYN_DROPPED,0,0);up(0);
    assert(!flush(false) && !sends);
    start();tap();tap();
    for (int i=0;i<3;i++) {
        raw(2,EV_KEY,KEY_VOLUMEUP,1,0);raw(2,EV_KEY,KEY_VOLUMEUP,0,0);
    }
    assert(!flush(false) && !sends);
    start();tap();tap();up(1);raw(2,EV_KEY,KEY_VOLUMEDOWN,1,0);up(0);
    assert(in.request && !flush(false) && !sends);
    start();tap();tap();up(1);up(0);physical.held=1;
    assert(!flush(false) && !sends);physical.held=0;assert(!flush(false) && !sends);
    start();tap();tap();up(1);up(0);assert(!flush(true) && !sends);
    start();tap();tap();boot+=110000;suspended+=110000;tap();assert(!sends);
    start();tap();tap();up(1);boot+=90000;
    raw(1,EV_KEY,KEY_VOLUMEUP,0,0);
    assert(!flush(false) && !sends);boot+=260000;
    raw(1,EV_SYN,SYN_REPORT,0,0);assert(!flush(false) && !sends);
    start();tap();tap();boot+=400000;
    raw(1,EV_KEY,KEY_VOLUMEUP,1,300000);up(0);assert(!flush(false) && !sends);
    start();send_mode=1;three();assert(sends==1);
    assert(!flush(false) && sends==1);
    start();tap();tap();up(1);up(0);send_mode=2;assert(flush(false)<0 && sends==1);
    start();ya11y_open(&in.shortcut,42);
    send_mode=3;three();assert(sends==2);
    three();assert(sends==2);
    assert(!in.request && !physical.held);
    puts("REC shortcut: valid triple, cooldown, exit, busy, suspend, delayed reports and stream errors OK");
}
#ifdef DEVICE_REPLAY
int main(void)
{
    int s[2];
    assert(!socketpair(AF_UNIX,SOCK_STREAM,0,s));
    accessibility(s[0]);
    const unsigned expected[]={KEY_LEFTALT,KEY_LEFTMETA,KEY_F5,KEY_F5,KEY_LEFTMETA,KEY_LEFTALT};
    for (int i=0;i<6;i++) {
        struct data_msg m;
        struct InputEvent e;
        assert(recv(s[1],&m,sizeof m,MSG_DONTWAIT)==sizeof m && m.type==DATA_MSG_INPUT_EVENT && m.size==sizeof e);
        assert(recv(s[1],&e,sizeof e,MSG_DONTWAIT)==sizeof e && e.type==INPUT_TYPE_KEY);
        assert((unsigned)e.key.keycode==expected[i] && e.key.action==(i<3 ? INPUT_ACTION_DOWN : INPUT_ACTION_UP));
    }
    char extra;
    assert(recv(s[1],&extra,1,MSG_DONTWAIT)<0 && errno==EAGAIN);
    close(s[0]);close(s[1]);
    return 0;
}
#endif
