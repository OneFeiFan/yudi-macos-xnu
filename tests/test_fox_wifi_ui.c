// SPDX-License-Identifier: MIT
// The production confirmation decisions, with synthetic time and cache rows.
// No system frameworks or network calls are available to this test.
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "session.h"
#include "candidate.h"

static void clock_limits(void)
{
    const struct yd_ticket first={88,1,YD_ABI,0};
    assert(!ui_remaining((struct yd_ticket){0},88,1,1));
    assert(!ui_remaining(first,87,1,1));
    assert(!ui_remaining(first,88,1,0));
    assert(!ui_remaining(first,88,0,1));
    assert(ui_remaining(first,88,1,1)==15);
    assert(ui_remaining(first,88+999999999,1,1)==15);
    assert(ui_remaining(first,88+1000000000,1,1)==14);
    assert(ui_remaining(first,88+359999999,125,3)==1);
    assert(!ui_remaining(first,88+360000000,125,3));
    assert(!ui_remaining(first,88+720000000,125,3));
    assert(!ui_remaining(first,UINT64_MAX,UINT32_MAX,1));
}

static void entry(void)
{
    const struct yd_ticket t={42,9,YD_ABI,0}, no={0};
    assert(ui_ready(1,1,1,1,1,0,no,0)==UI_READY);
    assert(ui_ready(0,1,1,1,1,0,t,15)==UI_NOT_ACTIVE);
    assert(ui_ready(1,0,1,1,1,0,t,15)==UI_LOCATION);
    assert(ui_ready(1,1,0,1,1,0,t,15)==UI_MISSING_STATION);
    assert(ui_ready(1,1,2,1,1,0,t,15)==UI_MANY_STATIONS);
    assert(ui_ready(1,1,1,0,1,0,t,15)==UI_MISSING_WLAN);
    assert(ui_ready(1,1,1,2,1,0,t,15)==UI_MISSING_WLAN);
    assert(ui_ready(1,1,1,1,0,0,t,15)==UI_POWER);
    assert(ui_ready(1,1,1,1,1,1,t,15)==UI_CONNECTED);
    assert(ui_ready(1,1,1,1,1,0,t,0)==UI_EXPIRED);
    assert(ui_ready(1,1,1,1,1,0,t,12)==UI_REVIEW);
    assert(ui_ready(1,1,1,1,1,0,no,0)==UI_READY);
}

static void choose(void)
{
    const struct yd_ticket first={200,3,YD_ABI,0}, next={201,4,YD_ABI,0};
    const unsigned char ssid[]="合成网络";
    struct yd_reply a,b;
    assert(yd_candidate(&a,first,1,ssid,sizeof ssid-1,
                        (const unsigned char *)"02:00:00:00:00:07",17));
    assert(yd_candidate(&b,first,1,ssid,sizeof ssid-1,
                        (const unsigned char *)"02:00:00:00:00:08",17));
    assert(ui_duplicate(&a,&b) && !ui_duplicate(&a,&a));
    assert(!strcmp((const char *)b.name,(const char *)ssid));
    assert(ui_guard(1,1,first,first,12)==UI_REVIEW);
    assert(ui_guard(0,1,first,first,12)==UI_NOT_ACTIVE);
    assert(ui_guard(1,0,first,first,12)==UI_LOCATION);
    assert(ui_guard(1,1,first,(struct yd_ticket){0},12)==UI_REPLACED);
    assert(ui_guard(1,1,first,next,12)==UI_REPLACED);
    assert(ui_guard(1,1,first,first,0)==UI_EXPIRED);
    for (unsigned i=UI_CANCEL;i<=UI_SUBMITTED;i++)
        assert(ui_final((enum ui_state)i,1,1,first,&a)==(enum ui_state)i);
    assert(ui_final(UI_REVIEW,1,1,first,NULL)==UI_NOT_SELECTED);
    assert(ui_final(UI_REVIEW,1,1,next,&a)==UI_REPLACED);
    assert(ui_final(UI_REVIEW,0,1,first,&a)==UI_CHANGED_AP);
    assert(ui_final(UI_REVIEW,1,0,first,&a)==UI_CHANGED_AP);
    assert(ui_final(UI_REVIEW,1,1,first,&a)==UI_REVIEW);
    a.action=YD_CANCEL;
    assert(ui_final(UI_REVIEW,1,1,first,&a)==UI_REPLACED);
    b.name[0]=0;
    assert(!ui_duplicate(&a,&b));
    assert(yd_candidate(&b,next,1,ssid,sizeof ssid-1,
                        (const unsigned char *)"02:00:00:00:00:08",17));
    assert(ui_final(UI_REVIEW,1,1,first,&b)==UI_REPLACED);
    assert(ui_final(UI_REVIEW,1,1,next,&b)==UI_REVIEW);
}

int main(void)
{
    clock_limits();
    entry();
    choose();
    puts("Wi-Fi UI PASS: idle, location, adapter, connected, continuous deadline, "
         "Chinese duplicate SSID, focus loss, cancel, cache invalidation, new ticket");
    return 0;
}
