// SPDX-License-Identifier: MIT
// Host-side test. No driver, real network identifiers or radio required.
#include "../tools/boot-menu/wifi/scan.c"
#include <assert.h>
#define ROW(id,ie,end) "id=" id "\nbssid=02:00:00:00:00:08\nfreq=2462\n" \
    "beacon_int=100\ncapabilities=0x0411\nlevel=-66\nie=" ie "\nupdate_idx=7\n" end "\n"
static struct yw_bss records[YW_SCAN_MAX];

static void expect(int fd, const char *cmd)
{
    char buf[128];
    ssize_t n = recv(fd, buf, sizeof buf, MSG_DONTWAIT);
    assert(n == (ssize_t)strlen(cmd) && !memcmp(buf, cmd, n));
}
static int reply(int fd, struct yw_scan *s, const char *msg)
{
    assert(send(fd, msg, strlen(msg), 0) == (ssize_t)strlen(msg));
    return yw_scan_step(s);
}
int main(void)
{
    int pair[2];
    assert(!socketpair(AF_UNIX, SOCK_DGRAM|SOCK_NONBLOCK, 0, pair));
    int p = pair[1];
    struct yw_scan s = { .fd=pair[0], .records=records, .until_ms=now_ms()+2000 };
    assert(!request(&s, "ATTACH", YW_ATTACH));
    expect(p, "ATTACH");
    assert(!reply(p,&s,"OK\n"));
    expect(p,"SCAN");
    assert(!reply(p,&s,"OK\n"));
    assert(!reply(p,&s,"<3>CTRL-EVENT-SCAN-STARTED"));
    assert(!reply(p,&s,"<3>CTRL-EVENT-SCAN-RESULTS "));
    expect(p,"BSS RANGE=0- MASK=42049f");
    assert(!reply(p,&s,ROW("0","0003610062","====") ROW("3","0003","====")));
    expect(p,"BSS RANGE=4- MASK=42049f");
    assert(reply(p,&s,ROW("9","0000","####"))==1);
    assert(s.phase==YW_DONE && s.pages==2 && s.count==2 && s.skipped==1);
    assert(records[0].name_len==3 && !memcmp(records[0].name,"a\0b",3));
    assert(records[0].capabilities==0x411 && records[0].dbm==-66 && records[0].update==7);
    assert(!records[1].name_len && records[1].id==9);
    s.phase=YW_PAGE;
    assert(reply(p,&s,ROW("9","0000","####"))==-ESTALE);
    s.phase=YW_PAGE;
    assert(reply(p,&s,"id=10\n")==-EPROTO);
    s.phase=YW_WAIT;
    assert(reply(p,&s,"<3>CTRL-EVENT-SCAN-FAILED ret=-1")==-EIO);
    s.phase=YW_WAIT;
    s.until_ms=now_ms();
    assert(yw_scan_step(&s)==-ETIMEDOUT);
    yw_scan_close(&s);
    expect(p,"DETACH");
    close(p);
    puts("scan event, pagination, raw SSID, truncation, timeout, detach OK");
}
