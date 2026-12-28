// SPDX-License-Identifier: MIT
#pragma once
// No target, network name, address or host boot identity is published.
// The foreground client must independently identify the intended AP via
// CoreWLAN and return its exact bytes with this particular live ticket.
#define YD_WAIT "YudiWirelessPending"
#define YD_WRITE "YudiWirelessDecision"
#define YD_ABI 0x59445731u
enum { YD_CANCEL=1, YD_CONFIRM=2, YD_SECONDS=15 };
struct yd_ticket {
    __UINT64_TYPE__ issued,serial;
    __UINT32_TYPE__ abi,reserved;
};
struct yd_reply {
    struct yd_ticket ticket;
    unsigned char action,length,address[6],name[32];
};
typedef char yd_size[(sizeof(struct yd_ticket)==24 && sizeof(struct yd_reply)==64)?1:-1];

static inline int yd_live(struct yd_ticket t)
{
    return t.issued && t.serial && t.abi==YD_ABI && !t.reserved;
}
static inline int yd_same(struct yd_ticket a,struct yd_ticket b)
{
    return yd_live(a) && !__builtin_memcmp(&a,&b,sizeof a);
}
