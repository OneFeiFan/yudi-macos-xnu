// SPDX-License-Identifier: MIT
// Control reports only. The stock evdev endpoints own all physical input.
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include <inttypes.h>

enum command { NONE, HALL, MCU, WAKE, VERSION, STATUS };
enum { RESUME_MS = 2000, WARM_MS = 120000, PERIOD_MS = 12000, REPORT = 66 };
struct cover {
    bool lit, connected, inhibited, version, status;
    bool hall_due, mcu_due, wake_due, ver_due, status_due;
    uint64_t until, next, send_after, deadline;
    uint64_t resume_until;
    unsigned connections, samples, wake_events;
    unsigned screen_acks, charge_acks, screen_reports, charge_reports;
    uint8_t screen_value, charge_value;
    bool screen_valid, charge_valid;
};

static uint8_t sum8(const uint8_t *b, size_t n)
{
    uint8_t s = 0;
    while (n--) s += *b++;
    return s;
}

// Nanoapp removes AA 42 before the write. Each call transfers one whole
// report, with a checksum over just its inner header and declared payload.
static void encode(uint8_t b[REPORT], enum command cmd, const uint8_t addr[6])
{
    memset(b, 0, REPORT);
    b[0]=0x32; b[2]=0x4e; b[3]=0x31; b[4]=0x80; b[5]=0x38; b[7]=1;
    switch (cmd) {
    case HALL: b[6]=0xa1; b[8]=1; break;
    case MCU: case VERSION:
        b[3]=0x30; b[5]=cmd==MCU ? 0x18 : 0x38; b[6]=1; break;
    case WAKE: b[6]=0x25; b[8]=1; break;
    case STATUS: b[6]=0x52; b[7]=6; memcpy(b+8, addr, 6); break;
    default: return;
    }
    b[8+b[7]]=sum8(b+2, 6+b[7]);
}

static void cancel(struct cover *c)
{
    c->wake_due=c->ver_due=c->status_due=false;
    c->version=c->status=c->connected=false;
    c->until=c->next=c->deadline=c->resume_until=0;
}

static void warm(struct cover *c, uint64_t now)
{
    if (!c->lit || c->inhibited) return;
    if (now >= c->until) c->until=now+WARM_MS;
    c->wake_due=true;
}

static void screen(struct cover *c, bool on, uint64_t now)
{
    if (c->lit == on) return;
    printf("SCREEN ms=%" PRIu64 " on=%d\n",now,on);
    // The driver sends 25/2d on resume. It also owns charging policy.
    // Allow early responses to arrive before the next panel poll.
    bool carry=on && c->connected && now<c->resume_until;
    if (!carry) cancel(c);
    c->resume_until=0;
    c->lit=on;
    if (!on) c->screen_valid=c->charge_valid=false;
    c->hall_due=c->mcu_due=on && !carry;
    if (on) warm(c,now);
    if (carry) printf("RESUME_CONNECTED ms=%" PRIu64 "\n",now);
}

static enum command due(struct cover *c, uint64_t now)
{
    if (c->resume_until && now>=c->resume_until) {
        printf("RESUME_EXPIRED ms=%" PRIu64 "\n",now);
        cancel(c);
    }
    if ((!c->lit && !c->resume_until) || now<c->send_after) return NONE;
    if (c->deadline && now>=c->deadline) {
        if (!c->version || !c->status)
            printf("INCOMPLETE ms=%" PRIu64 " version=%d status=%d\n",now,c->version,c->status);
        c->deadline=0;
    }
    if (c->until && now>=c->until) {
        c->until=0; c->wake_due=false;
        printf("WAKE_END ms=%" PRIu64 "\n",now);
    }
    enum command cmd;
    if (c->hall_due) { c->hall_due=false; cmd=HALL; }
    else if (c->inhibited) return NONE;
    else if (c->mcu_due) { c->mcu_due=false; cmd=MCU; }
    else if (c->lit && c->until && (c->wake_due || now>=c->next)) {
        c->wake_due=false; c->next=now+PERIOD_MS; cmd=WAKE;
    } else if (c->connected && c->ver_due) {
        c->ver_due=false; cmd=VERSION;
    } else if (c->connected && c->status_due) {
        c->status_due=false; cmd=STATUS; c->deadline=now+2000;
    } else return NONE;
    // The stock service issues 01 and 52 in the short IRQ-to-resume gap.
    c->send_after=now+(cmd==VERSION ? 2 : 100);
    return cmd;
}

static void init_cover(struct cover *c, uint64_t now)
{
    c->version=c->status=false;
    c->ver_due=c->status_due=true;
    c->deadline=0;
    warm(c,now);
}

static void receive(struct cover *c, const uint8_t *b, size_t n, uint64_t now)
{
    if (n<7 || (b[0]!=0x22 && b[0]!=0x23 && b[0]!=0x24 && b[0]!=0x26)
        || (b[1]!=0x30 && b[1]!=0x31) || (b[2]!=0x38 && b[2]!=0x18)
        || b[3]!=0x80) return;
    size_t len=b[5];
    if (n<7+len || b[6+len]!=sum8(b,6+len)) {
        printf("DROP ms=%" PRIu64 " cmd=%02x size=%zu invalid length or checksum\n",now,b[4],n);
        return;
    }
    if (b[2]==0x18 && b[1]!=0x30) return;
    if (b[4]==1 && len>=2) {
        printf("VERSION ms=%" PRIu64 " source=%s bytes=%zu connected=%d\n",now,
               b[2]==0x18?"803":"cover",len,c->connected);
        if (b[2]==0x38 && c->connected && !c->ver_due) c->version=true;
        return;
    }
    if (b[2]!=0x38) return;
    if (b[4]==0xa2 && b[0]!=0x22 && len>=13 && b[7]==0) {
        ++c->samples;
        uint8_t state=b[9]&0x63;
        bool ok=state==0x23 && b[18]==0;
        c->inhibited=b[18]!=0;
        if (!ok) {
            // Android can keep the initial screen window open while waiting
            // for contact. A cold 803 can report 00 before it senses the
            // cover. Only a confirmed disconnect or OCP cancels that window.
            if (c->connected || c->inhibited) {
                cancel(c);
                c->mcu_due=false;
            }
        } else if (!c->connected) {
            c->connected=true;
            ++c->connections;
            if (!c->lit) {
                c->resume_until=now+RESUME_MS;
                c->send_after=now;
            }
            init_cover(c,now);
        }
        printf("A2 ms=%" PRIu64 " raw=0x%02x masked=0x%02x ocp=%u connected=%d "
               "lit=%d key_r=%umV uart=%02x%02x powerup=%u pending=%d\n",
               now,b[9],state,b[18],c->connected,c->lit,b[10]+256u*b[11],
               b[13],b[12],b[17]>>4,c->resume_until!=0);
    } else if (b[4]==0xf0 && len>=2) {
        printf("ACK ms=%" PRIu64 " cmd=%02x result=%u\n",now,b[6],b[7]);
        if (!b[7] && b[6]==0x25) ++c->screen_acks;
        if (!b[7] && b[6]==0x2d) ++c->charge_acks;
    } else if ((b[4]==0x25 || b[4]==0x2d) && b[0]==0x22 && b[1]==0x31 && len==1) {
        // A generic F0 confirms receipt only. Record the returned value,
        // never infer a successful connection or change the charge limit.
        if (b[4]==0x25) {
            c->screen_valid=true; c->screen_value=b[6]; ++c->screen_reports;
        } else {
            c->charge_valid=true; c->charge_value=b[6]; ++c->charge_reports;
        }
        printf("REPLY ms=%" PRIu64 " cmd=%02x value=%02x\n",now,b[4],b[6]);
    } else if (b[4]==0x52 && len) {
        printf("STATUS ms=%" PRIu64 " bytes=%zu connected=%d\n",now,len,c->connected);
        if (c->connected && !c->status_due) c->status=true;
    } else if (b[4]==0x24 && len && b[6]<=1 && c->connected) {
        if (!c->ver_due && !c->status_due && !c->deadline) init_cover(c,now);
    }
}
