// SPDX-License-Identifier: MIT
#pragma once
#include "decision.h"

static inline int yd_digit(unsigned char c)
{
    if (c>='0' && c<='9') return c-'0';
    if (c>='a' && c<='f') return c-'a'+10;
    if (c>='A' && c<='F') return c-'A'+10;
    return -1;
}

// Only data from a complete cached CWNetwork, never a typed string,
// command-line argument, an interface address, or a previous connection.
static inline int yd_candidate(struct yd_reply *reply, struct yd_ticket ticket, int open,
                               const void *ssid, __SIZE_TYPE__ length,
                               const unsigned char *text, __SIZE_TYPE__ chars)
{
    if (!reply) return 0;
    __builtin_memset(reply,0,sizeof *reply);
    if (!yd_live(ticket) || !open || !ssid || !length || length>32 || !text || chars!=17)
        return 0;
    unsigned char addr[6];
    int any=0;
    for (unsigned i=0;i<6;++i) {
        int hi=yd_digit(text[3*i]),lo=yd_digit(text[3*i+1]);
        if (hi<0 || lo<0 || (i!=5 && text[3*i+2]!=':')) return 0;
        any|=addr[i]=(unsigned char)((hi<<4)|lo);
    }
    if (!any || (addr[0]&1)) return 0;
    reply->ticket=ticket;
    reply->action=YD_CONFIRM;
    reply->length=(unsigned char)length;
    __builtin_memcpy(reply->name,ssid,length);
    __builtin_memcpy(reply->address,addr,6);
    return 1;
}
