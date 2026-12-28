// SPDX-License-Identifier: MIT
// Offline R2 producer/slot replay with the actual patched supplicant types.
// All file-descriptor operations in scan-run.inc are replaced below.
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include "includes.h"
#include "common.h"
#include "wpa_supplicant_i.h"
#include "../tools/boot-menu/wifi/scan-slot.h"

static struct wpa_supplicant sta;
static struct wpa_global global;
static struct yw_radio_slot air = { .ticket.boot=11, .lifetime=1500 };
static unsigned ticks, r1, r2, writes;
static enum { active, legacy, busy, partial, malformed } mode;
static int fake_open(const char *path,int flags)
{
    assert(!strcmp(path,"/dev/xnu-wifi") && (flags & O_RDWR));
    return 99;
}
static int fake_fstat(int fd,struct stat *st)
{
    assert(fd==99);
    *st=(struct stat){.st_mode=S_IFCHR|0600};
    return 0;
}
static int fake_close(int fd) { assert(fd==99); return 0; }
static ssize_t fake_read(int fd,void *buf,size_t size)
{
    assert(fd==99);
    if (size==sizeof(struct yw_station_packet)) {
        ++r2;
        if (mode==legacy) { errno=EINVAL; return -1; }
        if (mode==busy) { errno=EAGAIN; return -1; }
        if (mode==partial) return 1;
        yw_station_issue(&air,buf,ticks);
        if (mode==malformed) ((struct yw_station_packet *)buf)->report.radio.abi=0;
    } else {
        assert(mode==legacy && size==sizeof(struct yw_radio_packet));
        ++r1;
        yw_radio_issue(&air,buf,ticks);
    }
    return (ssize_t)size;
}
static ssize_t fake_write(int fd,const void *buf,size_t size)
{
    assert(fd==99);
    ++writes;
    if (mode==legacy) {
        assert(size==sizeof(struct yw_radio_packet));
        assert(yw_radio_publish(&air,buf,ticks));
    } else {
        assert(mode==active && size==sizeof(struct yw_station_packet));
        assert(yw_station_publish(&air,buf,ticks));
    }
    return (ssize_t)size;
}
static struct wpa_supplicant *iface(struct wpa_global *g,const char *name)
{
    assert(g==&global && !strcmp(name,"wlan0"));
    return &sta;
}
#define open fake_open
#define fstat fake_fstat
#define close fake_close
#define read fake_read
#define write fake_write
#define wpa_supplicant_get_iface iface
#include "../tools/boot-menu/wifi/scan-run.inc"
#undef wpa_supplicant_get_iface
#undef write
#undef read
#undef close
#undef fstat
#undef open

static struct yw_station publish(int valid)
{
    struct yw_station_query reply={0};
    ++ticks;
    yw_report_radio(&global);
    yw_station_readback(&air,&reply,ticks);
    if (valid) {
        assert(reply.radio.status==YW_READY);
        assert(!memcmp(reply.station.addr,sta.own_addr,6));
        assert(yw_station_valid(&reply.station));
    } else {
        struct yw_station blank={0};
        assert(reply.radio.status==YW_STALE);
        assert(!memcmp(&reply.station,&blank,sizeof blank));
    }
    return reply.station;
}

int main(void)
{
    (void)yw_start; (void)yw_stop;
    sta.drv_priv=&sta;
    sta.wpa_state=WPA_SCANNING;
    memcpy(sta.ifname,"wlan0",6);
    sta.bssid[0]=2; sta.bssid[5]=42;
    sta.perm_addr[0]=2; sta.perm_addr[5]=43;
    publish(0); // no own address: don't use the AP or permanent address
    sta.own_addr[0]=3; publish(0);
    memcpy(sta.own_addr,sta.bssid,6); publish(0);
    sta.own_addr[5]=7;
    sta.ifname[4]='1'; publish(0);
    sta.ifname[4]='0';
    struct yw_station original=publish(1), current=publish(1);
    assert(yw_same_station(&original,&current));
    sta.wpa_state=WPA_COMPLETED;
    sta.assoc_freq=5180;
    current=publish(1);
    assert(yw_same_station(&original,&current));
    memset(&reported,0,sizeof reported); // producer restarted with the same MAC
    current=publish(1);
    assert(!yw_same_station(&original,&current));
    original=current;
    ticks+=1500; current=publish(1);
    assert(!yw_same_station(&original,&current));
    original=current;
    ++sta.own_addr[5]; current=publish(1);
    assert(!yw_same(original.generation,current.generation));
    sta.interface_removed=1; publish(0);
    sta.interface_removed=0; sta.wpa_state=WPA_INTERFACE_DISABLED; publish(0);
    sta.wpa_state=WPA_SCANNING;
    mode=legacy; publish(0);
    struct yw_radio_query q={.abi=YW_RADIO_ABI};
    yw_radio_readback(&air,&q,ticks);
    assert(q.status==YW_READY && q.value.flags==YW_RADIO_ON && r1==1);
    unsigned before=writes;
    mode=busy; yw_report_radio(&global);
    mode=partial; yw_report_radio(&global);
    mode=malformed; yw_report_radio(&global);
    assert(r1==1 && writes==before && r2==writes+3);
    mode=active; publish(1);
    yw_report_radio(NULL);
    assert(air.status==YW_STALE);
    puts("WIFI-3 WPA: own_addr only, lease expiry, change, restart, legacy R1 fallback only on EINVAL");
}
