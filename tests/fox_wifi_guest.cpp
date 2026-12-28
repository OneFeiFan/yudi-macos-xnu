// SPDX-License-Identifier: MIT
// Offline guest API boundary. D is an empty temporary directory.
//   ln -s "$PWD/source/xnulinux/xnu-patches/include" "$D/linux64"
//   c++ -std=c++17 -Wall -Wextra -Werror -I"$D" tests/fox_wifi_guest.cpp -o "$D/guest"
//   "$D/guest"
#include <cassert>
#include <cstdio>
#include <linux64/linux64_abi.h>
#include "../tools/boot-menu/wifi/scan-client.h"

// Exercise the production C++ implementation, substituting only the ARM
// assembly call with a local scripted peer using the real shared ABI.
#define _LINUX64_LINUX64_H_
static unsigned long linux64_hook;
static unsigned calls;
enum class Peer { legacy, wrong_tag, wrong_ack, current };
static Peer peer;
static yw_radio_query response;
static yw_station_query stationResponse;

static unsigned long linux64_call2(linux64_call call, unsigned long a1, unsigned long a2)
{
    ++calls;
    assert(static_cast<unsigned>(call) == YUDI_LINUX64_WIFI && a2 == YW_SCAN_ABI);
    auto *req = reinterpret_cast<linux64_buf_req *>(a1);
    assert(req && req->buf && req->result == 0);
    if (req->len==sizeof(yw_station_query)) {
        auto *q=static_cast<yw_station_query *>(req->buf);
        assert(q->radio.abi==YW_STATION_ABI && q->radio.status==YW_ERROR);
        if (peer==Peer::legacy) return 0; // R1 kernel rejects unknown length
        *q=stationResponse;
        if (peer==Peer::wrong_tag) q->radio.abi=YW_RADIO_ABI;
        req->result=peer==Peer::wrong_ack ? YW_RADIO_ABI : YW_STATION_ABI;
        return 0;
    }
    assert(req->len==16);
    if (peer == Peer::legacy) {
        // A scan-only kernel checks length before touching a yw_query.
        assert(req->len != sizeof(yw_query));
        return 0;
    }
    auto *q = static_cast<yw_radio_query *>(req->buf);
    assert(q->abi == YW_RADIO_ABI && q->status == YW_ERROR);
    assert(!q->value.flags && !q->value.mhz && !q->value.dbm);
    *q = response;
    if (peer == Peer::wrong_tag) q->abi = YW_SCAN_ABI;
    req->result = peer == Peer::wrong_ack ? YW_SCAN_ABI : YW_RADIO_ABI;
    return 0;
}
#include "../tools/boot-menu/wifi/scan-guest.cpp"

static void expect(unsigned status, unsigned flags = 0, unsigned mhz = 0, int dbm = 0)
{
    yw_radio out = {0xffff, 65535, 42};
    assert(yudi_wifi_radio(&out) == status);
    assert(out.flags == flags && out.mhz == mhz && out.dbm == dbm);
}

static void station()
{
    const yw_station id={{29,13},{2,3,4,5,6,7},{}};
    auto check = [&](unsigned expected) {
        yw_station out=id;
        yw_radio state={YW_RADIO_ON,0,0};
        assert(yudi_wifi_station(&out,&state)==expected);
        if (expected==YW_READY) {
            assert(yw_same_station(&id,&out) && state.flags==YW_RADIO_ON);
        } else {
            unsigned char zero[sizeof(out)]={};
            assert(!__builtin_memcmp(&out,zero,sizeof(out)));
            assert(!state.flags && !state.mhz && !state.dbm);
        }
    };
    stationResponse={{YW_STATION_ABI,YW_READY,{YW_RADIO_ON,0,0}},id};
    peer=Peer::legacy; check(YW_ERROR);
    peer=Peer::wrong_ack; check(YW_ERROR);
    peer=Peer::wrong_tag; check(YW_ERROR);
    peer=Peer::current; check(YW_READY);
    stationResponse.radio.status=YW_STALE; check(YW_STALE);
    stationResponse.radio.status=YW_BUSY; check(YW_BUSY);
    stationResponse.radio.status=YW_READY;
    stationResponse.radio.value.flags=0; check(YW_ERROR);
    stationResponse.radio.value.flags=YW_RADIO_ON;
    stationResponse.station.addr[0]=3; check(YW_ERROR);
    stationResponse.station=id; stationResponse.station.generation.boot=0; check(YW_ERROR);
    stationResponse.station=id; stationResponse.station.generation.serial=0; check(YW_ERROR);
    stationResponse.station=id; stationResponse.station.reserved[1]=1; check(YW_ERROR);
    stationResponse.station=id;
    yw_radio air{};
    assert(yw_bound_radio(&id,&air)==YW_READY);
    ++stationResponse.station.generation.boot;
    assert(yw_bound_radio(&id,&air)==YW_STALE && !air.flags);
    std::puts("R2 guest: session binding, R1/invalid rejection, no stale MAC");
}

int main()
{
    assert(yudi_wifi_radio(nullptr) == YW_ERROR);
    expect(YW_ERROR);
    assert(!calls);
    linux64_hook = 1;
    constexpr unsigned link = YW_RADIO_ON | YW_RADIO_ASSOC | YW_RADIO_FREQ;
    response = {YW_RADIO_ABI, YW_READY, {link, 5180, 0}};
    peer = Peer::legacy;
    expect(YW_ERROR);
    peer = Peer::wrong_ack;
    expect(YW_ERROR);
    peer = Peer::wrong_tag;
    expect(YW_ERROR);
    peer = Peer::current;
    expect(YW_READY, link, 5180);
    assert(calls == 4);
    response.status = YW_BUSY;
    expect(YW_BUSY);
    response.status = YW_STALE;
    expect(YW_STALE);
    response.status = YW_PENDING;
    expect(YW_ERROR);
    response.status = 0xffffffffu;
    expect(YW_ERROR);
    response.status = YW_READY;
    response.value = {YW_RADIO_ASSOC, 0, 0};
    expect(YW_ERROR);
    response.value = {link, 44000, 0};
    expect(YW_ERROR);
    response.value = {link, 2412, -52};
    expect(YW_ERROR);
    response.value.flags |= YW_RADIO_SIGNAL;
    expect(YW_READY, link | YW_RADIO_SIGNAL, 2412, -52);
    response.value = {YW_RADIO_ON, 0, 0};
    expect(YW_READY, YW_RADIO_ON);
    response.value = {};
    expect(YW_READY);
    station();
    std::puts("radio: guest 832 short request, legacy rejection, status, payload, clearing OK");
}
