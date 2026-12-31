// SPDX-License-Identifier: MIT
#include <assert.h>
#include "../tools/boot-menu/keyboard/cover.h"

static void tx(enum command cmd, const char *prefix, size_t n)
{
    const uint8_t addr[]={1,2,3,4,5,6};
    uint8_t b[REPORT];
    encode(b,cmd,addr);
    assert(!memcmp(b,prefix,n));
    for (;n<REPORT;n++) assert(!b[n]);
}

int main(void)
{
    tx(HALL,"\x32\0\x4e\x31\x80\x38\xa1\1\1\xda",10);
    tx(MCU,"\x32\0\x4e\x30\x80\x18\1\1\0\x18",10);
    tx(WAKE,"\x32\0\x4e\x31\x80\x38\x25\1\1\x5e",10);
    tx(VERSION,"\x32\0\x4e\x30\x80\x38\1\1\0\x38",10);
    tx(STATUS,"\x32\0\x4e\x31\x80\x38\x52\6\1\2\3\4\5\6\xa4",15);
    struct cover c={0};
    uint8_t a[]={0x23,0x31,0x38,0x80,0xa2,13,1,0,0,3,0xa4,6,2,16,0xf9,0xff,15,0x60,0,0xe2};
    uint8_t f[]={0x23,0x31,0x38,0x80,0xa2,13,1,0,0,0x43,0xa5,6,2,16,0xf9,0xff,15,0x40,0,3};
    uint8_t ack[]={0x22,0x31,0x38,0x80,0xf0,2,0x2d,0,0x2a};
    uint8_t cold[]={0x23,0x31,0x38,0x80,0xa2,13,1,0,0,0,0,0,1,16,0xf9,0xff,15,0x80,0,0x54};
    struct cover boot={0};
    screen(&boot,true,0);
    assert(due(&boot,0)==HALL);
    receive(&boot,cold,sizeof cold,110);
    assert(boot.samples==1 && !boot.connected && due(&boot,110)==MCU);
    assert(due(&boot,210)==WAKE);
    receive(&boot,f,sizeof f,10280);
    assert(due(&boot,12210)==WAKE && !boot.connected);
    screen(&c,true,0);
    assert(due(&c,0)==HALL);
    receive(&c,a,sizeof a,8);
    assert(c.samples==1 && !c.connected);
    assert(due(&c,100)==MCU && due(&c,200)==WAKE);
    receive(&c,ack,sizeof ack,540);
    receive(&c,f,sizeof f,9710);
    assert(c.samples==2 && !c.connected && !c.status && !c.version);
    assert(due(&c,12199)==NONE && due(&c,12200)==WAKE);
    assert(due(&c,120000)==NONE && !c.until);
    // First use a synthetic transition and damaged frames.
    a[9]=0x23;
    receive(&c,a,sizeof a,120002);
    for (size_t i=0;i<sizeof a;i++) receive(&c,a,i,120003);
    assert(c.samples==2 && !c.connected);
    a[19]=sum8(a,19);
    receive(&c,a,sizeof a,120010);
    assert(c.connections==1 && c.connected && due(&c,120010)==WAKE);
    assert(due(&c,120110)==VERSION && due(&c,120210)==STATUS);
    receive(&c,a,sizeof a,120410);
    assert(c.connections==1 && due(&c,120410)==NONE);
    uint8_t ver[]={0x23,0x30,0x18,0x80,1,2,2,4,0};
    ver[8]=sum8(ver,8);
    receive(&c,ver,sizeof ver,120420);
    assert(!c.version);
    ver[2]=0x38; ver[8]=sum8(ver,8);
    receive(&c,ver,sizeof ver,120430);
    ver[4]=0x52; ver[8]=sum8(ver,8);
    receive(&c,ver,sizeof ver,120440);
    assert(c.version && c.status);
    receive(&c,f,sizeof f,120450);
    assert(!c.connected && !c.version && !c.status && due(&c,133000)==NONE);
    receive(&c,a,sizeof a,134000);
    assert(c.connections==2 && due(&c,134000)==WAKE);
    screen(&c,false,134010);
    assert(due(&c,134200)==NONE);
    receive(&c,a,sizeof a,134250);
    assert(c.connected && c.resume_until);
    receive(&c,f,sizeof f,134260);
    assert(!c.connected && !c.resume_until && due(&c,134300)==NONE);
    screen(&c,true,135000);
    assert(due(&c,135000)==HALL);
    a[18]=1; a[19]=sum8(a,19);
    receive(&c,a,sizeof a,135100);
    assert(!c.connected && due(&c,135500)==NONE);
    // Same yudi Android trace: wake IRQ at 29619, unsolicited A2 while
    // suspended, both queries before the first screen-on notification.
    const uint8_t ok[]={0x23,0x31,0x38,0x80,0xa2,13,1,0,0,0x23,0xfe,1,2,16,0xf9,0xff,15,0x20,0,0x17};
    uint8_t on[]={0x22,0x31,0x38,0x80,0x25,1,1,0x32};
    uint8_t ch[]={0x22,0x31,0x38,0x80,0x2d,1,0,0x39};
    const uint8_t receipt[]={0x22,0x31,0x38,0x80,0xf0,2,0x25,0,0x22};
    struct cover r={0};
    screen(&r,true,13466);
    receive(&r,f,sizeof f,15386);
    screen(&r,false,25930);
    assert(due(&r,29619)==NONE && !r.connected);
    receive(&r,ok,sizeof ok,29621);
    assert(r.connected && r.resume_until && !r.lit && r.connections==1);
    assert(due(&r,29626)==VERSION && due(&r,29628)==STATUS);
    assert(due(&r,29800)==NONE);
    screen(&r,true,29932);
    assert(r.connected && !r.resume_until && r.connections==1);
    assert(due(&r,29932)==WAKE);
    receive(&r,receipt,sizeof receipt,29944);
    receive(&r,ack,sizeof ack,29955);
    assert(r.screen_acks==1 && r.charge_acks==1 && !r.screen_valid && !r.charge_valid);
    receive(&r,on,sizeof on-1,29956);
    ch[7]^=1;
    receive(&r,ch,sizeof ch,29957);
    assert(!r.screen_reports && !r.charge_reports);
    ch[7]^=1;
    receive(&r,on,sizeof on,29958);
    receive(&r,ch,sizeof ch,29959);
    assert(r.screen_valid && r.screen_value==1 && r.charge_valid && r.charge_value==0);
    assert(!r.status && !r.version);
    screen(&r,false,31000);
    assert(!r.screen_valid && !r.charge_valid);
    receive(&r,ok,sizeof ok,32000);
    receive(&r,a,sizeof a,32001); // overcurrent before resume
    assert(r.inhibited && !r.connected && !r.resume_until && due(&r,32100)==NONE);
    receive(&r,ok,sizeof ok,33000);
    assert(due(&r,33000)==VERSION);
    assert(due(&r,35000)==NONE && !r.connected);
    receive(&r,ok,sizeof ok,36000);
    screen(&r,true,39000);
    assert(!r.connected && due(&r,39000)==HALL);
    puts("cover protocol replay passed");
}
