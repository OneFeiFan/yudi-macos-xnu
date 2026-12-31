// SPDX-License-Identifier: GPL-3.0-or-later
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <sys/socket.h>
#ifndef WIDTH
#define WIDTH 2880
#define HEIGHT 1800
#endif
#include "pen-evdev.h"
int main(int argc, char **argv) {
    assert(argc==2);
    int s[2]; assert(!socketpair(AF_UNIX,SOCK_SEQPACKET,0,s));
    struct yp_reader r={.keys=argv[1]}; unlink(r.keys);
    struct InputEvent ev[YUDI_PEN_RECORDS]={0};
    struct {struct data_msg hdr; struct InputEvent ev;} w[YUDI_PEN_RECORDS];
    #define SEND(near,own) ({ ev[3].tablet_frame.flags=(near)?TABLET_FLAG_PROXIMITY:0; ev[3].tablet_frame.buttons=(own); \
        assert(!yp_publish(&r,0,s[0],ev) && recv(s[1],w,sizeof w,0)==sizeof w); w[3].ev.tablet_frame.buttons; })
    assert(SEND(1,0)==0);                                   // no Bluetooth, no file
    int f=open(r.keys,O_RDWR|O_CREAT,0600);
    #define HOLD(k) assert(pwrite(f,&(char){k},1,0)==1)
    HOLD(1); assert(SEND(1,0)==TABLET_BUTTON_PRIMARY);
    HOLD(2); assert(SEND(1,0)==TABLET_BUTTON_SECONDARY);
    HOLD(3); assert(SEND(1,0)==(TABLET_BUTTON_PRIMARY|TABLET_BUTTON_SECONDARY));
    HOLD(0); assert(SEND(1,TABLET_BUTTON_PRIMARY)==TABLET_BUTTON_PRIMARY); // a panel that knows them
    HOLD(1); assert(SEND(0,0)==0);                          // gone: nothing stays pressed
    unlink(r.keys); puts("SIDE_KEYS ok"); return 0;
}
