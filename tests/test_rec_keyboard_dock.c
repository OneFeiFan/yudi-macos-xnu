// SPDX-License-Identifier: GPL-3.0-or-later
// Synthetic capabilities only. DOCK=0 records the behaviour before dock.patch.
#include <assert.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <unistd.h>
static int mock_ioctl(int fd, unsigned long req, void *arg);
#define YK_COVER_STATUS "cover-state"
#define YK_COVER_LIVE "manager-state"
#include <sys/wait.h>
#define ioctl mock_ioctl
#include "keyboard-hotplug.h"
#undef ioctl

static struct input_id id;
static int keys;
static void set(uint8_t *bits, int code) { bits[code/8] |= (uint8_t)(1u << (code%8)); }
static int mock_ioctl(int fd, unsigned long req, void *arg)
{
    if (fd!=77) {
        struct stat st,cover;
        assert(!fstat(fd,&st) && !stat("inputs/event12",&cover));
        id=(struct input_id){.bustype=st.st_ino==cover.st_ino ? BUS_VIRTUAL : BUS_BLUETOOTH,
                             .vendor=0x15d9,.product=0x00a3};
        keys=1;
        if (req==EVIOCSCLOCKID) return 0;
    }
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

#if DOCK
static void write_node(const char *name,const char *text)
{
    FILE *f=fopen(name,"w");
    assert(f && fputs(text,f)>=0 && !fclose(f));
}

static void contacts(int data,int reader)
{
    const char *ok="Connected=[1] Power=[1] POGOPIN=[OK] versionKeyboard=[1234]\n";
    const char *error="Connected=[1] Power=[1] POGOPIN=[ERROR] versionKeyboard=[null] versionTouchpad=[null]\n";
    // The lock is process-owned. Only another process can see it.
    int ctl=open(YK_COVER_LIVE,O_RDWR|O_CREAT|O_TRUNC,0600);
    struct flock lock={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    assert(ctl>=0 && !fcntl(ctl,F_SETLK,&lock));
    for (int state=0;state<=1;state++) {
        write_node(YK_COVER_STATUS,state?error:ok);
        assert(pwrite(ctl,state?"1":"0",1,0)==1);
        pid_t pid=fork();
        assert(pid>=0);
        if (!pid) _exit(yk_contact_fault(state)==!state ? 0 : 1);
        int status;
        assert(waitpid(pid,&status,0)==pid && WIFEXITED(status) && WEXITSTATUS(status)==0);
    }
    close(ctl);
    assert(yk_contact_fault(false)); // stale connected byte cannot override ERROR
    struct pollfd pf[YK_POLL_COUNT];
    struct yk_hotplug h={0};
    struct InputEvent out[4];
    assert(!mkdir("inputs",0700));
    write_node("inputs/event12","");
    write_node("inputs/event19","");
    write_node(YK_COVER_STATUS,error);
    assert(!yk_start(&h,pf,data,"inputs"));
    assert(h.source==YK_BT && !strcmp(h.node,"event19"));
    // Status changes without any new evdev nodes, even while idle.
    assert(!yk_emit(&h.keys,data,KEY_LEFTMETA,true) && drain(reader,out)==1);
    // The measured hall response was OK for nine seconds with no
    // keyboard version, then returned to ERROR. Keep the working link.
    write_node(YK_COVER_STATUS,"Connected=[1] Power=[1] POGOPIN=[OK] versionKeyboard=[null] versionTouchpad=[null]\n");
    assert(!yk_contacts(&h,pf,data) && h.source==YK_BT && !drain(reader,out));
    write_node(YK_COVER_STATUS,error);
    assert(!yk_scan(&h,pf,data) && h.source==YK_BT && !drain(reader,out));
    h.next_contact_ms=0;
    write_node(YK_COVER_STATUS,ok);
    assert(!yk_contacts(&h,pf,data));
    assert(h.source==YK_I2C && !strcmp(h.node,"event12"));
    assert(drain(reader,out)==1 && out[0].key.action==INPUT_ACTION_UP);
    assert(!yk_emit(&h.keys,data,KEY_C,true) && drain(reader,out)==1);
    uint64_t generation=h.generation;
    write_node(YK_COVER_STATUS,"");
    h.next_contact_ms=0;
    assert(!yk_contacts(&h,pf,data) && generation==h.generation && !drain(reader,out));
    write_node(YK_COVER_STATUS,"Connected=[0] Power=[0]\n");
    h.next_contact_ms=0;
    pf[YK_DEVICE].revents=POLLIN;
    assert(!yk_contacts(&h,pf,data) && !pf[YK_DEVICE].revents && h.source==YK_BT);
    assert(drain(reader,out)==1 && out[0].key.keycode==KEY_C && out[0].key.action==INPUT_ACTION_UP);
    assert(!unlink("inputs/event19"));
    assert(!yk_scan(&h,pf,data) && h.source==YK_I2C && h.keys.owner);
    write_node("inputs/event19","");
    assert(!yk_scan(&h,pf,data) && h.source==YK_BT);
    assert(!yk_unplug(&h,pf,data));
    yk_close(&pf[YK_WATCH]);
}
#endif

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
#if DOCK
    contacts(p[0],p[1]);
#endif
    puts("KBD-DOCK OK: vendor node, siblings refused, priority, release");
    return 0;
}
