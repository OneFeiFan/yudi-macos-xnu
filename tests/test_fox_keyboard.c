// SPDX-License-Identifier: GPL-3.0-or-later
// Synthetic replay only. No real evdev node, keyboard or device is opened.
#include <assert.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>
#include "anland_device.h"

static int mock_ioctl(int fd, unsigned long req, void *arg);
static ssize_t mock_send(int fd, const void *data, size_t n, int flags);
#define ioctl mock_ioctl
#define send mock_send
#include "keyboard-input.h"
#undef ioctl
#undef send

_Static_assert(sizeof(anland_device_input_t) == sizeof(struct InputEvent), "wire size");
_Static_assert(sizeof(struct data_msg) == 8 && sizeof(struct InputEvent) == 20, "Anland ABI");

static int pair[2], io_fail, short_send, interrupted;
static struct yk_caps device;
static struct yk_keyboard k;

static void set(uint8_t *bits, int code) { bits[code / 8] |= 1u << (code % 8); }
static struct yk_caps keys(uint16_t bus)
{
    struct yk_caps c = {.bus=bus};
    set(c.key, KEY_A); set(c.key, KEY_SPACE); set(c.key, KEY_ENTER);
    set(c.key, KEY_VOLUMEUP); set(c.key, KEY_VOLUMEDOWN);
    return c;
}

static int mock_ioctl(int fd, unsigned long req, void *arg)
{
    assert(fd==1234);
    if (req==EVIOCGID) *(struct input_id *)arg = (struct input_id){.bustype=device.bus};
    else if (req==EVIOCGPROP(sizeof device.prop)) memcpy(arg, device.prop, sizeof device.prop);
    else if (req==EVIOCGBIT(EV_KEY, sizeof device.key)) memcpy(arg, device.key, sizeof device.key);
    else if (req==EVIOCGBIT(EV_ABS, sizeof device.abs)) memcpy(arg, device.abs, sizeof device.abs);
    else if (req==EVIOCGBIT(EV_REL, sizeof device.rel)) {
        if (io_fail) return -1;
        memcpy(arg, device.rel, sizeof device.rel);
    } else assert(0);
    return 0;
}

static ssize_t mock_send(int fd, const void *data, size_t n, int flags)
{
    assert(fd==pair[0] && flags==(MSG_DONTWAIT|MSG_NOSIGNAL));
    if (interrupted) { interrupted=0; errno=EINTR; return -1; }
    if (short_send) return (ssize_t)n-1;
    return send(fd,data,n,flags);
}

static void expect(int code, int action)
{
    struct data_msg hdr;
    anland_device_input_t event;
    assert(recv(pair[1], &hdr, sizeof hdr, MSG_DONTWAIT)==(ssize_t)sizeof hdr);
    assert(hdr.type==DATA_MSG_INPUT_EVENT && hdr.size==sizeof event);
    assert(recv(pair[1], &event, sizeof event, MSG_DONTWAIT)==(ssize_t)sizeof event);
    assert(event.type==ANLAND_DEVICE_IN_KEY && event.key.keycode==code && event.key.action==action);
    assert(event.padding[2]==0 && event.padding[3]==0);
}

static void quiet(void)
{
    char byte;
    assert(recv(pair[1], &byte, 1, MSG_DONTWAIT)<0 && errno==EAGAIN);
}

static void feed(unsigned token, int type, int code, int value)
{
    const struct input_event e={.type=type, .code=code, .value=value};
    assert(yk_feed(&k,pair[0],token,&e)==0);
}
static void key(unsigned t, int code, int value) { feed(t,EV_KEY,code,value); }
static void sync_frame(unsigned t) { feed(t,EV_SYN,SYN_REPORT,0); }
static void attach(unsigned t, uint16_t bus)
{
    struct yk_caps c=keys(bus);
    assert(yk_attach(&k,pair[0],t,&c)==1);
}

static void capabilities(void)
{
    struct yk_caps c;
    device=keys(BUS_I2C);
    assert(!yk_probe(1234,&c) && yk_classify(&c)==YK_KEYS);
    io_fail=1;
    assert(yk_probe(1234,&c)<0 && yk_classify(&c)==0);
    c=keys(BUS_VIRTUAL);
    assert(!yk_attach(&k,pair[0],1,&c) && !yk_volume_code(&c,"gpio-keys"));
    c=keys(BUS_HOST);
    assert(!yk_attach(&k,pair[0],1,&c) && !yk_volume_code(&c,"gpio-keys"));
    c=(struct yk_caps){.bus=BUS_HOST};
    set(c.key,KEY_VOLUMEUP);
    assert(!yk_volume_code(&c,"other") && yk_volume_code(&c,"gpio-keys")==KEY_VOLUMEUP);
    struct yk_caps resin={.bus=0};
    set(resin.key,KEY_VOLUMEDOWN);
    assert(yk_volume_code(&resin,"pmic_resin")==KEY_VOLUMEDOWN);
    assert(!yk_volume_code(&resin,"gpio-keys"));
    c.bus=BUS_USB;
    assert(!yk_volume_code(&c,"gpio-keys"));
    set(c.rel,REL_X); set(c.rel,REL_Y); set(c.key,BTN_LEFT);
    assert(yk_classify(&c)==YK_REL_POINTER && !yk_attach(&k,pair[0],1,&c));
    set(c.abs,ABS_MT_POSITION_X); set(c.abs,ABS_MT_POSITION_Y);
    assert(yk_classify(&c)==YK_MT && !yk_attach(&k,pair[0],1,&c));
    set(c.key,KEY_A); set(c.key,KEY_SPACE); set(c.key,KEY_ENTER);
    assert(yk_classify(&c)==(YK_KEYS|YK_MT));
    set(c.prop,INPUT_PROP_DIRECT);
    assert(!yk_classify(&c) && !yk_attach(&k,pair[0],1,&c));
    assert(!k.owner);
}

static void ordinary(void)
{
    attach(11,BUS_BLUETOOTH);
    const struct input_event pre={.type=EV_KEY,.code=KEY_A,.value=1};
    assert(!yk_feed(&k,-1,11,&pre));
    sync_frame(11); quiet();
    key(11,KEY_LEFTSHIFT,1); key(11,KEY_A,1); quiet();
    interrupted=1; sync_frame(11);
    expect(KEY_LEFTSHIFT,0); expect(KEY_A,0);
    key(11,KEY_A,1); key(11,KEY_A,2); key(11,KEY_A,-1);
    key(11,KEY_POWER,1); key(11,KEY_SYSRQ,1); key(11,KEY_VOLUMEDOWN,1); key(11,KEY_VOLUMEUP,1);
    key(11,KEY_MUTE,1); key(11,BTN_LEFT,1); key(11,KEY_MAX,1); key(11,65535,1);
    feed(11,EV_ABS,ABS_MT_POSITION_X,1); feed(11,EV_REL,REL_X,1);
    sync_frame(11); quiet();
    key(11,KEY_A,0); key(11,KEY_A,0); key(11,KEY_LEFTSHIFT,0);
    key(11,KEY_F12,1); key(11,KEY_F12,0); sync_frame(11);
    expect(KEY_A,1); expect(KEY_LEFTSHIFT,1); expect(KEY_F12,0); expect(KEY_F12,1);
    quiet();
    for (int code=KEY_1; code<=KEY_7; ++code) key(11,code,1);
    key(11,KEY_RIGHTMETA,1); sync_frame(11);
    for (int code=KEY_1; code<=KEY_6; ++code) expect(code,0);
    expect(KEY_RIGHTMETA,0); quiet();
    assert(!yk_release(&k,pair[0]));
    for (int code=KEY_1; code<=KEY_6; ++code) expect(code,1);
    expect(KEY_RIGHTMETA,1); quiet();
}

static void switch_sources(void)
{
    key(11,KEY_LEFTCTRL,1); key(11,KEY_S,1); sync_frame(11);
    expect(KEY_LEFTCTRL,0); expect(KEY_S,0);
    key(11,KEY_B,1); // pending frame is discarded on handover
    attach(22,BUS_I2C);
    expect(KEY_S,1); expect(KEY_LEFTCTRL,1);
    attach(33,BUS_USB); attach(22,BUS_I2C);
    assert(k.owner==22);
    key(11,KEY_A,1); sync_frame(11); key(33,KEY_A,1); sync_frame(33); quiet();
    key(22,KEY_A,1); sync_frame(22); expect(KEY_A,0);
    attach(44,BUS_I2C); expect(KEY_A,1);
    assert(!yk_detach(&k,pair[0],22) && k.owner==44);
    key(22,KEY_A,1); sync_frame(22); quiet();
    assert(!yk_detach(&k,pair[0],44) && k.owner==33);
    key(33,KEY_A,2); sync_frame(33); quiet();
    key(33,KEY_RIGHTALT,1); sync_frame(33); expect(KEY_RIGHTALT,0);
    assert(!yk_detach(&k,pair[0],33) && k.owner==11);
    expect(KEY_RIGHTALT,1); quiet();
}

static void recovery(void)
{
    key(11,KEY_LEFTMETA,1); sync_frame(11); expect(KEY_LEFTMETA,0);
    key(11,KEY_A,1); feed(11,EV_SYN,SYN_DROPPED,0); expect(KEY_LEFTMETA,1);
    key(11,KEY_C,1); sync_frame(11); key(11,KEY_C,0); sync_frame(11); quiet();
    key(11,KEY_B,1); sync_frame(11); expect(KEY_B,0);
    for (int i=0; i<33; ++i) key(11,KEY_A,1);
    expect(KEY_B,1); sync_frame(11); quiet();
    key(11,KEY_C,1); sync_frame(11); expect(KEY_C,0);
    assert(!yk_detach(&k,pair[0],11) && !k.owner && k.regular==0);
    expect(KEY_C,1); quiet();
}
static void stream_failure(void)
{
    struct input_event sync={.type=EV_SYN,.code=SYN_REPORT};
    attach(55,BUS_USB); key(55,KEY_A,1);
    short_send=1;
    assert(yk_feed(&k,pair[0],55,&sync)<0 && k.broken && errno==EIO);
    short_send=0;
    assert(yk_feed(&k,pair[0],55,&sync)<0 && yk_release(&k,pair[0])<0);
    quiet();
    close(pair[1]); close(pair[0]);
    assert(!socketpair(AF_UNIX,SOCK_STREAM,0,pair));
    k=(struct yk_keyboard){0}; attach(66,BUS_I2C); key(66,KEY_Z,1);
    close(pair[1]);
    assert(yk_feed(&k,pair[0],66,&sync)<0 && k.broken && errno==EPIPE);
    close(pair[0]);
}

int main(void)
{
    assert(!socketpair(AF_UNIX,SOCK_STREAM,0,pair));
    capabilities(); ordinary(); switch_sources(); recovery(); stream_failure();
    puts("KBD-1 synthetic replay OK: capabilities, keys, handover, recovery, transport");
    return 0;
}
