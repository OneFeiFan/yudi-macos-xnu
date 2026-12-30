// SPDX-License-Identifier: GPL-3.0-or-later
// Synthetic capabilities only. DOCK=0 records the behaviour before dock.patch.
#include <assert.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <unistd.h>
static int mock_ioctl(int fd, unsigned long req, void *arg);
#define ioctl mock_ioctl
#include "keyboard-hotplug.h"
#undef ioctl

static struct input_id id;
static int keys;
static void set(uint8_t *bits, int code) { bits[code/8] |= (uint8_t)(1u << (code%8)); }
static int mock_ioctl(int fd, unsigned long req, void *arg)
{
    assert(fd==77);
    if (req==EVIOCGID) memcpy(arg,&id,sizeof id);
    else memset(arg,0,_IOC_SIZE(req));
    if (keys && _IOC_NR(req)==_IOC_NR(EVIOCGBIT(EV_KEY,0))) {
        set(arg,KEY_A); set(arg,KEY_SPACE); set(arg,KEY_ENTER); set(arg,KEY_VOLUMEUP);
    }
    return 0;
}

static struct yk_caps probe(uint16_t bus, uint16_t vendor, uint16_t product, int full)
{
    struct yk_caps c;
    id=(struct input_id){.bustype=bus,.vendor=vendor,.product=product};
    keys=full;
    assert(!yk_probe(77,&c));
    return c;
}

static unsigned drain(int fd, struct InputEvent *out)
{
    struct { struct data_msg h; struct InputEvent e; } __attribute__((packed)) m;
    unsigned n=0;
    while (recv(fd,&m,sizeof m,MSG_DONTWAIT)==(ssize_t)sizeof m) out[n++]=m.e;
    return n;
}

int main(void)
{
    // Addresses recorded from the vendor driver on yudi. Not a live device.
    struct yk_caps dock=probe(BUS_VIRTUAL,0x15d9,0x00a3,1);
    if (!DOCK) {
        assert(yk_source_for(&dock)==YK_SOURCES);
        puts("KBD-DOCK baseline drops 0006:15d9:00a3");
        return 0;
    }
    assert(yk_source_for(&dock)==YK_I2C && yk_classify(&dock)==YK_KEYS);
    // A volume bit on the accessory must never join the chassis exit chord.
    assert(!yk_volume_code(&dock,"gpio-keys") && !yk_volume_code(&dock,"pmic_resin"));

    // REC's virtual touch and uinput nodes advertise whole key maps too.
    const uint16_t other[][2]={{0,0},{0x15d9,0x00a1},{0x15d9,0x00a2},{0x15d9,0x00a4},{0x1234,0x00a3}};
    for (unsigned i=0;i<sizeof other/sizeof other[0];++i) {
        struct yk_caps c=probe(BUS_VIRTUAL,other[i][0],other[i][1],1);
        assert(!yk_classify(&c) && yk_source_for(&c)==YK_SOURCES);
    }
    struct yk_caps empty=probe(BUS_VIRTUAL,0x15d9,0x00a3,0);
    assert(yk_source_for(&empty)==YK_SOURCES);
    struct yk_caps direct=dock;
    set(direct.prop,INPUT_PROP_DIRECT);
    assert(yk_source_for(&direct)==YK_SOURCES);
    struct yk_caps usb=probe(BUS_USB,0x15d9,0x00a3,1), bt=probe(BUS_BLUETOOTH,1,2,1);
    assert(yk_source_for(&usb)==YK_USB && yk_source_for(&bt)==YK_BT);

    int p[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,p));
    struct yk_keyboard k={0};
    struct InputEvent out[16];
    #define KEYS(t,c,v) do { struct input_event e={.type=EV_KEY,.code=c,.value=v},s={.type=EV_SYN}; \
        assert(!yk_feed(&k,p[0],t,&e) && !yk_feed(&k,p[0],t,&s)); } while (0)
    assert(yk_attach(&k,p[0],1,&bt)==1);
    KEYS(1,KEY_LEFTMETA,1);
    assert(drain(p[1],out)==1);
    // Docking wins, and releases what the detached link still held.
    assert(yk_attach(&k,p[0],2,&dock)==1);
    assert(drain(p[1],out)==1 && out[0].key.keycode==KEY_LEFTMETA && out[0].key.action==INPUT_ACTION_UP);
    KEYS(1,KEY_B,1);
    assert(!drain(p[1],out));
    KEYS(2,KEY_LEFTMETA,1); KEYS(2,KEY_C,1); KEYS(2,KEY_VOLUMEUP,1); KEYS(2,KEY_C,0);
    assert(drain(p[1],out)==3 && out[1].key.keycode==KEY_C && out[1].key.action==INPUT_ACTION_DOWN);
    assert(!yk_detach(&k,p[0],2));
    assert(drain(p[1],out)==1 && out[0].key.keycode==KEY_LEFTMETA && out[0].key.action==INPUT_ACTION_UP);
    assert(k.owner==1);
    puts("KBD-DOCK OK: vendor node, siblings refused, priority, release");
    return 0;
}
