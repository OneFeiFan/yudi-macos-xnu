// SPDX-License-Identifier: MIT
// Real REC socket or fixture -> production slot -> guest iterator. Only
// the kernel boundary is local in this test. Never report SSIDs or BSSIDs.
#include "../tools/boot-menu/wifi/scan-client.h"
#include "../tools/boot-menu/wifi/scan-slot.h"
#include "../tools/boot-menu/wifi/scan.h"
#include "../tools/boot-menu/wifi/wcl-scan.h"
#include <assert.h>
#include <sys/wait.h>
#include <stdlib.h>
#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>

static struct yw_slot slot = { .key.boot = 27 };
static struct yw_client client, competitor;
static struct yw_snapshot bank;
static int contention;

unsigned yudi_wifi_query(struct yw_query *q, unsigned op, unsigned n)
{
    q->operation = op;
    q->index = n;
    q->count = 0;
    if (contention) return YW_BUSY;
    yw_query_slot(&slot, q);
    return q->status;
}

static unsigned scan(void)
{
    struct yw_scan s;
    int r = yw_scan_open(&s, bank.records);
    while (!r) {
        struct pollfd p = { .fd = s.fd, .events = POLLIN };
        int n = poll(&p, 1, 500);
        if (n < 0 && errno == EINTR) continue;
        assert(n >= 0 && !(p.revents & (POLLERR | POLLHUP | POLLNVAL)));
        r = yw_scan_step(&s);
    }
    yw_scan_close(&s);
    printf("radio status=%d pages=%u valid=%u skipped=%u\n", r,s.pages,s.count,s.skipped);
    assert(r == 1 && s.count > 0);
    return s.count;
}

static void put32(unsigned char *p, uint32_t value) { memcpy(p,&value,4); }

static void wcl_checks(void)
{
    struct yw_filter f;
    struct yw_message out;
    unsigned char address[6] = {0}, reply[12];
    memset(reply, 0xff, sizeof reply);
    assert(!yw_hw_address(address, reply, sizeof reply));
    address[0] = 1;
    assert(!yw_hw_address(address, reply, sizeof reply));
    address[0] = 2;
    address[5] = 9;
    assert(!yw_hw_address(address, reply, 11) && reply[0] == 0xff);
    assert(yw_hw_address(address, reply, sizeof reply) && yw_u32(reply) == 1);
    assert(!memcmp(reply+4, address, 6) && !reply[10] && !reply[11]);
    unsigned char request[112] = {0};
    put32(request+64, 1);
    struct yw_bss b = { .mhz=5745, .dbm=-57, .addr={2,3,4,5,6,7}, .name_len=3,
                        .name={'a',0,'b'}, .ie_len=8, .ie={0,3,'a',0,'b',1,1,0x82} };
    assert(yw_scan_filter(request,87,&f) < 0);
    put32(request+84, 2);
    assert(yw_scan_filter(request,111,&f) < 0);
    put32(request+92, 11);
    put32(request+96, 8);
    assert(!yw_scan_filter(request,112,&f) && !yw_beacon(&f,&b,&out));
    put32(request+104,149);
    put32(request+108,16);
    put32(request+28,3);
    memcpy(request+32,b.name,3);
    assert(!yw_scan_filter(request,112,&f));
    assert(yw_beacon(&f,&b,&out)==76 && out.data[39]==149 && yw_u32(out.data)==8);
    assert(!memcmp(out.data+68,b.ie,8) && !memcmp(out.data+6,b.name,3));
    b.mhz=2462;
    assert(yw_beacon(&f,&b,&out)==76 && out.data[39]==11);
    // A valid 2048-byte IE sequence fits. A larger, also well-formed
    // record must be skipped intact; the next valid BSS still reaches WCL.
    struct yw_bss large = b;
    for (unsigned n=8; n < 2048; n+=255) {
        large.ie[n]=221;
        large.ie[n+1]=253;
    }
    large.ie_len=2048;
    assert(yw_beacon(&f,&large,&out)==0x844 && yw_u32(out.data)==2048);
    large.ie[2048]=221;
    large.ie_len=2050;
    assert(!yw_beacon(&f,&large,&out));
    assert(yw_beacon(&f,&b,&out)==76 && yw_u32(out.data)==8);
    b.mhz=5955;
    assert(!yw_beacon(&f,&b,&out));
    b.mhz=2412;
    assert(!yw_beacon(&f,&b,&out));
    b.mhz=2462;
    b.ie_len--;
    assert(!yw_beacon(&f,&b,&out));
    b.ie_len++;
    b.ie[4]='x';
    assert(!yw_beacon(&f,&b,&out));
    put32(request+64,2);
    assert(yw_scan_filter(request,112,&f)==-2);
    put32(request+64,1);
    put32(request+28,33);
    assert(yw_scan_filter(request,112,&f)<0);
    put32(request+28,0);
    request[20]=1;
    assert(yw_scan_filter(request,112,&f)<0);
}

static void choose(const struct yw_bss *b, int live, const char *script)
{
    unsigned char request[0x22a] = {0};
    struct yw_target t;
    struct yw_join_events events;
    put32(request+16,1);
    put32(request+28,b->name_len);
    memcpy(request+32,b->name,b->name_len);
    memcpy(request+540,b->addr,6);
    put32(request+532,1);
    assert(yw_open_target(request, sizeof(request)-1,&t)==-1);
    const unsigned protected_fields[]={20,68,72,212,532};
    for(unsigned i=0;i<5;i++) {
        put32(request+protected_fields[i],2);
        assert(yw_open_target(request,sizeof(request),&t)==-2);
        put32(request+protected_fields[i], i==4 ? 1:0);
    }
    assert(!yw_open_target(request,sizeof(request),&t));
    t.name[0] ^= 1;
    assert(yudi_wifi_join(&client,&t)==YW_STALE);
    t.name[0] ^= 1;
    assert(yudi_wifi_join(&client,&t)==YW_PENDING);
    assert(yudi_wifi_next(&client)==YW_PENDING);
    struct yw_receipt r = {.key=bank.key,.status=YW_READY};
    assert(!yw_complete(&slot,&r));
    r.key=slot.key;
    r.status=YW_PENDING;
    assert(!yw_complete(&slot,&r));
    r.status=YW_READY;
    if (live) {
        assert(slot.active==YW_JOIN && !memcmp(&slot.target,&t,sizeof t));
        pid_t child=yw_join_open(&slot.target,script);
        int code;
        assert(child>0 && waitpid(child,&code,0)==child);
        if (!WIFEXITED(code) || WEXITSTATUS(code)) {
            printf("YUDI_LINK_FAILED result=%d\n",WIFEXITED(code)?WEXITSTATUS(code):-1);
            exit(5);
        }
    }
    assert(yw_complete(&slot,&r) && !yw_complete(&slot,&r));
    assert(yudi_wifi_next(&client)==YW_READY && client.total==0);
    assert(yudi_wifi_stop(&client)==YW_READY);
    assert(yudi_wifi_join(&client,&t)==YW_STALE);
    yw_join_result(&events,&t,0);
    assert(events.link[6] && !memcmp(events.completion+4,b->addr,6));
    yw_join_result(&events,&t,1);
    assert(!events.link[6] && events.association[0] && events.completion[0]);
    printf("YUDI_WIFI_WCL_LOCAL join=%s stale=discarded protected=rejected\n",live?"real-ap":"fixture");
}

int main(int argc, char **argv)
{
    wcl_checks();
    int select_ap = argc == 4 && !strcmp(argv[1],"--select-authorized-open");
    int live = select_ap || (argc == 2 && !strcmp(argv[1], "--live-scan"));
    if (!live && argc != 1) return 2;
    assert(yudi_wifi_begin(&client) == YW_PENDING);
    assert(yudi_wifi_begin(&competitor) == YW_BUSY);
    assert(yudi_wifi_next(&client) == YW_PENDING);
    bank.key = slot.key;
    assert(yudi_wifi_stop(&client) == YW_READY);
    assert(!yw_can_publish(&slot,&bank));
    assert(yudi_wifi_begin(&client) == YW_PENDING);
    assert(!yw_can_publish(&slot,&bank));
    bank.key = slot.key;
    bank.status = YW_READY;
    bank.count = YW_SCAN_MAX + 1;
    assert(!yw_bank_ok(&bank));
    if (live) {
        bank.count = scan();
    } else {
        bank.count = YW_SCAN_MAX;
        for (unsigned i=0; i<bank.count; i++) {
            bank.records[i].mhz = 5180;
            bank.records[i].id = i;
            bank.records[i].addr[0]=2;
            bank.records[i].addr[5]=i;
            bank.records[i].name_len = 3;
            memcpy(bank.records[i].name, "a\0b", 3);
        }
        bank.records[0].ie_len = YW_IE_MAX+1;
        assert(!yw_bank_ok(&bank));
        bank.records[0].ie_len = 0;
    }
    assert(yw_bank_ok(&bank) && yw_can_publish(&slot,&bank));
    slot.bank = &bank;
    assert(!yw_can_publish(&slot,&bank));
    for (unsigned i=0; i<bank.count; i++) {
        contention = 1;
        assert(yudi_wifi_next(&client) == YW_BUSY);
        contention = 0;
        assert(yudi_wifi_next(&client) == YW_READY && client.total == bank.count);
        assert(!memcmp(&client.request.record, &bank.records[i], sizeof(struct yw_bss)));
    }
    assert(yudi_wifi_next(&client) == YW_STALE);
    contention = 1;
    assert(yudi_wifi_stop(&client) == YW_BUSY);
    contention = 0;
    assert(yudi_wifi_stop(&client) == YW_READY);
    if (!live) choose(bank.records,0,NULL);
    if (select_ap) {
        struct yw_bss *target=NULL;
        struct yw_filter f={0};
        struct yw_message msg;
        unsigned candidates=0, emitted=0;
        for (unsigned i=0; i<bank.count; i++) {
            struct yw_bss *b=&bank.records[i];
            if (!yw_beacon(&f,b,&msg)) continue;
            emitted++;
            if (b->name_len && b->name_len==strlen(argv[2]) &&
                !memcmp(b->name,argv[2],b->name_len) && !(b->capabilities&0x10)) {
                candidates++;
                target=b;
            }
        }
        printf("YUDI_WCL eligible=%u matches=%u\n",emitted,candidates);
        if (candidates!=1) return 3;
        choose(target,1,argv[3]);
    }
    assert(yudi_wifi_begin(&client) == YW_PENDING);
    assert(yudi_wifi_next(&client) == YW_PENDING);
    slot.key.boot++;
    assert(yudi_wifi_next(&client) == YW_STALE);
    assert(yudi_wifi_stop(&client) == YW_STALE);
    printf("YUDI_WIFI_LOCAL_LOOP received=%u identical=yes cancelled=discarded restart=stale\n",bank.count);
    return 0;
}
