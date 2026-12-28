// SPDX-License-Identifier: MIT
// Standalone offline test, from the repository root:
//   mkdir -p out/rec-radio-1228
//   cc -std=c11 -Wall -Wextra -Werror tests/fox_wifi_radio.c -o out/rec-radio-1228/radio
//   out/rec-radio-1228/radio
// Optional: against a patched source tree W built with YUDI_REC_SCAN=1,
// also exercise the production sampler with real wpa_supplicant types:
//   cc -std=gnu11 -O2 -Wall -Werror -DYW_WPA_TEST -I"$W/wpa_supplicant" -I"$W/src" -I"$W/src/utils" tests/fox_wifi_radio.c -o out/rec-radio-1228/sta
//   out/rec-radio-1228/sta
// No station, /dev node, network, credentials or hardware required.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../tools/boot-menu/wifi/wcl-scan.h"
#include "../tools/boot-menu/wifi/scan-slot.h"
#ifdef YW_WPA_TEST
#include "includes.h"
#include "common.h"
#include <fcntl.h>
#include "wpa_supplicant_i.h"
#include "../tools/boot-menu/wifi/scan-run.inc"
#endif

enum { ON = YW_RADIO_ON, LINK = ON | YW_RADIO_ASSOC, CHANNEL = LINK | YW_RADIO_FREQ };
static struct yw_radio_slot air = { .ticket.boot = 17, .lifetime = 1500 };
static struct yw_radio_packet pkt;

static void expect(unsigned now, unsigned status, unsigned flags, unsigned mhz)
{
    struct yw_radio_query q = { YW_RADIO_ABI, YW_READY, { CHANNEL, 2412, -42 } };
    yw_radio_readback(&air, &q, now);
    assert(q.status == status && q.value.flags == flags);
    assert(q.value.mhz == mhz && !q.value.dbm);
}

static void report(unsigned now, unsigned flags, unsigned mhz)
{
    yw_radio_issue(&air, &pkt, now);
    assert(pkt.report.abi == YW_RADIO_ABI && pkt.report.status == YW_STALE);
    expect(now, YW_BUSY, 0, 0);
    pkt.report.status = YW_READY;
    pkt.report.value = (struct yw_radio){ flags, mhz, 0 };
    assert(yw_radio_publish(&air, &pkt, now + 1));
    expect(now + 1, YW_READY, flags, mhz);
}

#ifdef YW_WPA_TEST
static void sample(const struct wpa_supplicant *sta, unsigned status, unsigned flags,
                   unsigned mhz)
{
    static unsigned now = 10000;
    yw_radio_issue(&air, &pkt, ++now);
    yw_radio_sample(sta, &pkt.report);
    assert(yw_radio_publish(&air, &pkt, now));
    expect(now, status, flags, mhz);
}

static void station(void)
{
    // Only sample, never register a timer or open the character device.
    (void)yw_start;
    (void)yw_stop;
    struct wpa_supplicant sta = {0};
    sample(NULL, YW_STALE, 0, 0);
    sample(&sta, YW_STALE, 0, 0);
    sta.drv_priv = &sta;
    sta.assoc_freq = 5180;
    sta.wpa_state = WPA_INTERFACE_DISABLED;
    sample(&sta, YW_READY, 0, 0);
    sta.wpa_state = WPA_SCANNING;
    sample(&sta, YW_READY, ON, 0);
    sta.wpa_state = WPA_4WAY_HANDSHAKE;
    sample(&sta, YW_READY, ON, 0);
    sta.wpa_state = WPA_COMPLETED;
    sample(&sta, YW_READY, CHANNEL, 5180);
    sta.assoc_freq = 65536 + 5180;
    sample(&sta, YW_READY, LINK, 0);
    sta.assoc_freq = 2462;
    sample(&sta, YW_READY, CHANNEL, 2462);
    sta.disconnected = 1;
    sample(&sta, YW_READY, ON, 0);
    sta.disconnected = 0;
    sta.wpa_state = WPA_DISCONNECTED;
    sample(&sta, YW_READY, ON, 0);
    sta.interface_removed = 1;
    sample(&sta, YW_STALE, 0, 0);
    puts("radio: station state, handshake, channel, disconnect, removal OK");
}
#endif

static void wcl_replies(void)
{
    struct yw_radio r = {0};
    unsigned p[6], c[4];
    const unsigned zero[6] = {0};
    _Static_assert(sizeof p == YW_POWER_BYTES && sizeof c == YW_CHANNEL_BYTES, "WCL reply size");
    assert(yw_power_reply(YW_READY, &r, p, sizeof p) == YW_READY);
    assert(!memcmp(p, (unsigned[6]){1, 1, 0}, sizeof p));
    r.flags = YW_RADIO_ON;
    assert(yw_power_reply(YW_READY, &r, p, sizeof p) == YW_READY);
    assert(!memcmp(p, (unsigned[6]){1, 1, 1}, sizeof p));
    r.flags |= YW_RADIO_ASSOC;
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c) == YW_STALE);
    r.flags |= YW_RADIO_FREQ;
    r.mhz = 2484;
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c) == YW_READY);
    assert(!memcmp(c, (unsigned[4]){1, 1, 14, 8}, sizeof c));
    r.mhz = 5180;
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c) == YW_READY);
    assert(!memcmp(c, (unsigned[4]){1, 1, 36, 16}, sizeof c));
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c - 1) == YW_ERROR);
    assert(!memcmp(c, (unsigned[4]){1, 1, 36, 16}, sizeof c));
    assert(yw_power_reply(YW_READY, &r, p, sizeof p + 1) == YW_ERROR);
    assert(!memcmp(p, (unsigned[6]){1, 1, 1}, sizeof p));
    assert(yw_power_reply(YW_STALE, &r, p, sizeof p) == YW_STALE);
    assert(!memcmp(p, zero, sizeof p));
    r.mhz = 5955;
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c) == YW_STALE);
    assert(!memcmp(c, zero, sizeof c));
    r.flags = YW_RADIO_FREQ;
    memset(c, 0xff, sizeof c);
    assert(yw_channel_reply(YW_READY, &r, c, sizeof c) == YW_ERROR);
    assert(!memcmp(c, zero, sizeof c));
}

static void identity(void)
{
    struct yw_radio_slot slot={.ticket.boot=12,.lifetime=1500};
    struct yw_station_packet p;
    struct yw_station_query got;
    struct yw_radio_packet v1;
    struct yw_radio_query r1={.abi=YW_RADIO_ABI};
    memset(&got,0xff,sizeof got);
    yw_station_issue(&slot,&p,10);
    assert(p.report.radio.abi==YW_STATION_ABI && p.report.radio.status==YW_STALE);
    yw_station_readback(&slot,&got,10);
    assert(got.radio.status==YW_BUSY && !got.station.addr[0]);
    p.report.radio.status=YW_READY;
    p.report.radio.value.flags=ON;
    struct yw_station id={.generation=p.ticket,.addr={2,0,0,0,0,1}};
    p.report.station=id;
    assert(yw_station_publish(&slot,&p,11));
    assert(!yw_station_publish(&slot,&p,11)); // replay
    yw_radio_readback(&slot,&r1,11);
    assert(r1.status==YW_READY && r1.value.flags==ON); // old guest
    yw_station_readback(&slot,&got,11);
    assert(got.radio.status==YW_READY && yw_same_station(&id,&got.station));
    yw_station_issue(&slot,&p,20);
    assert(yw_same(p.report.station.generation,id.generation) && !p.report.station.addr[0]);
    p.report.radio.status=YW_READY;
    p.report.radio.value.flags=ON;
    p.report.station=id;
    struct yw_station_packet foreign=p;
    ++foreign.ticket.boot;
    assert(!yw_station_publish(&slot,&foreign,22));
    assert(yw_station_publish(&slot,&p,22));
    yw_station_readback(&slot,&got,1519);
    assert(got.radio.status==YW_READY);
    yw_station_readback(&slot,&got,1520);
    assert(got.radio.status==YW_STALE && !got.station.addr[0] && !got.station.generation.boot);
    for (int invalid=0; invalid<7; ++invalid) {
        yw_station_issue(&slot,&p,1600);
        assert(!p.report.station.generation.serial);
        p.report.radio.status=YW_READY;
        p.report.radio.value.flags=ON;
        p.report.station=id;
        p.report.station.generation=p.ticket;
        switch (invalid) {
        case 0: p.report.station=id; break; // expired owner
        case 1: p.report.station.addr[0]=3; break;
        case 2: memset(p.report.station.addr,0,sizeof id.addr); break;
        case 3: p.report.station.reserved[1]=1; break;
        case 4: p.report.radio.value.flags=0; break;
        case 5: p.report.radio.abi=YW_RADIO_ABI; break;
        case 6: ++p.report.station.generation.boot; break;
        }
        assert(!yw_station_publish(&slot,&p,1601));
        yw_station_readback(&slot,&got,1601);
        assert(got.radio.status==YW_STALE && !got.station.addr[0]);
    }
    yw_radio_issue(&slot,&v1,1700);
    v1.report.status=YW_READY; v1.report.value.flags=ON;
    p.ticket=v1.ticket;
    assert(!yw_station_publish(&slot,&p,1700));
    assert(yw_radio_publish(&slot,&v1,1701)); // old producer
    yw_station_readback(&slot,&got,1701);
    assert(got.radio.status==YW_STALE && !got.station.addr[0]);
    yw_radio_readback(&slot,&r1,1701);
    assert(r1.status==YW_READY && r1.value.flags==ON);
    puts("R2 host: old peers, stale, mixed packet formats, replay, invalid addresses OK");
}
int main(void)
{
    identity();
    wcl_replies();
    struct yw_slot scan = { .key.boot = 17 };
    struct yw_query q = { .operation = YW_BEGIN };
    yw_query_slot(&scan, &q);
    assert(q.status == YW_PENDING);
    expect(1, YW_STALE, 0, 0);
    report(10, CHANNEL, 5180);
    struct yw_radio_packet old = pkt;
    assert(!yw_radio_publish(&air, &old, 12)); // Already consumed.
    expect(1509, YW_READY, CHANNEL, 5180);
    expect(1510, YW_STALE, 0, 0);
    report(1600, ON, 0);
    report(1700, 0, 0);
    yw_radio_issue(&air, &pkt, 1800);
    assert(!yw_radio_publish(&air, &old, 1801));
    old = pkt;
    old.ticket.boot++;
    assert(!yw_radio_publish(&air, &old, 1802));
    expect(1802, YW_BUSY, 0, 0);
    assert(yw_radio_publish(&air, &pkt, 1803)); // Explicit shutdown.
    expect(1803, YW_STALE, 0, 0);
    yw_radio_issue(&air, &pkt, 2000);
    pkt.report.status = YW_READY;
    assert(!yw_radio_publish(&air, &pkt, 3500)); // Expired before write.
    expect(3500, YW_STALE, 0, 0);
    yw_radio_issue(&air, &pkt, 3600);
    expect(5100, YW_STALE, 0, 0); // Producer vanished after read.
    const struct yw_radio invalid[] = {
        { YW_RADIO_ASSOC, 0, 0 }, { ON | YW_RADIO_FREQ, 2412, 0 },
        { CHANNEL, 0, 0 }, { CHANNEL, 7126, 0 }, { LINK, 5180, 0 },
        { ON, 0, -55 }, { LINK | YW_RADIO_SIGNAL, 0, 0 }, { 0x100u, 0, 0 },
    };
    for (unsigned i = 0; i < sizeof invalid / sizeof *invalid; i++) {
        yw_radio_issue(&air, &pkt, 5200 + i);
        pkt.report.status = YW_READY;
        pkt.report.value = invalid[i];
        assert(!yw_radio_publish(&air, &pkt, 5200 + i));
        expect(5200 + i, YW_STALE, 0, 0);
    }
    yw_radio_issue(&air, &pkt, 5300);
    pkt.report.abi = YW_SCAN_ABI;
    assert(!yw_radio_publish(&air, &pkt, 5300));
    q.operation = YW_GET;
    yw_query_slot(&scan, &q);
    assert(q.status == YW_PENDING && scan.key.serial == 1);
    q.operation = YW_END;
    yw_query_slot(&scan, &q);
    assert(q.status == YW_READY);
    puts("radio: freshness, busy, expiry, stale tickets, invalid values, scan isolation OK");
#ifdef YW_WPA_TEST
    station();
#endif
    return 0;
}
