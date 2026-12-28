// SPDX-License-Identifier: MIT
// One selected Unix endpoint per existing slirp loop. The control owner, not
// Ethernet traffic, arms and revokes. Do not share this state across threads.
#pragma once
#if defined(YUDI_WIFI_ROUTE) && YUDI_WIFI_ROUTE
#include <rec-files-route.h>
#else
#include "../../installer/network/rec-files.h"
#endif

enum rf_phase { RF_IDLE, RF_WAIT, RF_OPEN, RF_DRAIN, RF_CONFIRMED, RF_REVOKED, RF_FAILED };
struct rf_session {
    enum rf_phase phase;
    int64_t until;
    uint32_t syn, server_next, guest_end, host_end;
    uint16_t port;
    uint8_t client;
#if defined(YUDI_WIFI_ROUTE) && YUDI_WIFI_ROUTE
    struct { uint8_t mac[6]; int64_t until; } leases[16];
#endif
    bool syn_ack, guest_fin, host_fin, acked, owner_done;
    // A removed guestfwd cannot invalidate a live Unix stream. Never admit
    // its original TCP tuple to the same instance again, even after revoke.
    uint8_t used[65536 / 8];
};

static inline bool rf_active(const struct rf_session *s) {
    return s->phase == RF_WAIT || s->phase == RF_OPEN || s->phase == RF_DRAIN;
}

static inline void rf_close(struct rf_session *s, enum rf_phase why) {
    s->phase = why;
    s->until = 0;
    s->port = 0;
    s->client = 0;
    s->syn = s->server_next = s->guest_end = s->host_end = 0;
    s->syn_ack = s->guest_fin = s->host_fin = s->acked = s->owner_done = false;
}

#if defined(YUDI_WIFI_ROUTE) && YUDI_WIFI_ROUTE
// Observe only DHCP ACKs actually sent by this slirp instance. A guest's
// self-assigned address, DISCOVER or OFFER is not evidence of a lease.
static inline void rf_lease(struct rf_session *s,const uint8_t *f,size_t n,int64_t now) {
    if (now<0 || n<286 || memcmp(f+12,"\x08\x00\x45",3) || f[23]!=17 ||
        memcmp(f+26,"\xc0\xa8\x4d\x01",4) || memcmp(f+34,"\0\x43\0\x44",4) ||
        memcmp(f+42,"\x02\x01\x06",3) || !rec_files_guest(f+58) ||
        memcmp(f+278,"\x63\x82\x53\x63",4)) return;
    size_t end=34u+(f[38]<<8)+f[39];
    if (end>n) return;
    unsigned ack=0;
    uint32_t seconds=0;
    for (size_t i=282;i<end;) {
        unsigned t=f[i++];
        if (!t) continue;
        if (t==255) break;
        if (i==end) return;
        unsigned size=f[i++];
        if (size>end-i) return;
        if (t==53 && size==1) ack=f[i]==5;
        if (t==51 && size==4)
            seconds=((uint32_t)f[i]<<24)|((uint32_t)f[i+1]<<16)|(f[i+2]<<8)|f[i+3];
        i+=size;
    }
    if (!ack || !seconds) return;
    unsigned idx=f[61]-16;
    if (s->client==f[61] && memcmp(s->leases[idx].mac,f+70,6)) rf_close(s,RF_REVOKED);
    memcpy(s->leases[idx].mac,f+70,6);
    s->leases[idx].until=now+1000LL*seconds;
}
#endif

// Deadlines are absolute CLOCK_BOOTTIME milliseconds. Re-check after every
// poll and on both directions, including while dispatching old completions.
static inline bool rf_live(struct rf_session *s, int64_t now) {
#if defined(YUDI_WIFI_ROUTE) && YUDI_WIFI_ROUTE
    if (s->client && now>=s->leases[s->client-16].until) rf_close(s,RF_REVOKED);
#endif
    if (rf_active(s) && (now < 0 || now >= s->until)) rf_close(s, RF_REVOKED);
    return rf_active(s);
}

static inline bool rf_grant(struct rf_session *s, int64_t now, int64_t deadline) {
    if (rf_active(s) || now < 0 || deadline <= now || deadline-now > 90000) return false;
    rf_close(s, RF_WAIT);
    s->until = deadline;
    return true;
}

static inline bool rf_done(struct rf_session *s, int64_t now) {
    if (!rf_live(s, now) || s->phase!=RF_OPEN || !s->guest_fin) return false;
    s->owner_done = true;
    if (s->acked) rf_close(s, RF_CONFIRMED);
    else s->phase = RF_DRAIN;
    return true;
}

static inline unsigned rf_u16(const uint8_t *p) { return p[0]*256u+p[1]; }
static inline uint32_t rf_u32(const uint8_t *p) {
    return ((uint32_t)rf_u16(p)<<16)|rf_u16(p+2);
}
static inline unsigned rf_sum(const uint8_t *p, size_t n, unsigned sum) {
    for (; n>=2; n-=2,p+=2) sum += rf_u16(p);
    if (n) sum += (unsigned)*p << 8;
    while (sum >> 16) sum=(sum & 65535)+(sum >> 16);
    return sum;
}

// Caller first limits to a complete, unfragmented IPv4/TCP alias frame.
// Verify checksums before any side effect, including spending a grant or
// considering the final ACK. slirp can silently drop a damaged frame.
static inline bool rf_valid(const uint8_t *ip) {
    unsigned n=rf_u16(ip+2)-20;
    return rf_sum(ip,20,0)==65535 && rf_sum(ip+20,n,rf_sum(ip+12,8,n+6))==65535;
}
static inline unsigned rf_data(const uint8_t *tcp) {
    return rf_u16(tcp-18)-20-4*(tcp[12]>>4);
}

// Ordinary Ethernet continues through the original bootstrap/online policy.
static inline bool rf_input(struct rf_session *s, const uint8_t *f, size_t n,
                            bool online, bool bootstrap, int64_t now) {
    if (!rec_files_packet(f,n,online,rf_live(s,now),bootstrap)) return false;
    if (f[13]!=0 || memcmp(f+30,"\xc0\xa8\x4d\x04",4)) return true;
#if defined(YUDI_WIFI_ROUTE) && YUDI_WIFI_ROUTE
    unsigned idx=f[29]-16;
    if (now>=s->leases[idx].until || memcmp(s->leases[idx].mac,f+6,6)) return false;
#endif
    const uint8_t *t=f+34;
    unsigned port=rf_u16(t), flags=t[13];
    if (!port || !rf_valid(f+14) || (s->port && f[29]!=s->client)) return false;
    if (flags & 2) {
        if ((flags & 0x3f)!=2 || rf_data(t)) return false;
        if (s->port)
            return s->phase==RF_WAIT && s->port==port && s->syn==rf_u32(t+4);
        uint8_t mask=1u<<(port%8);
        if (s->used[port/8]&mask) return false;
        s->used[port/8]|=mask;
        s->port=(uint16_t)port;
        s->client=f[29];
        s->syn=rf_u32(t+4);
        return true;
    }
    if (s->port!=port) return false;
    if (flags & 4) return true; // let slirp consume the reset before release
    if (!(flags & 16)) return false;
    if (s->phase==RF_WAIT && (!s->syn_ack || rf_u32(t+4)!=s->syn+1u ||
                              rf_u32(t+8)!=s->server_next)) return false;
    if (flags & 1) {
        uint32_t end=rf_u32(t+4)+rf_data(t)+1u;
        if (s->guest_fin && s->guest_end!=end) return false;
        s->guest_fin=true;
        s->guest_end=end;
    }
    return true;
}

static inline bool rf_output(struct rf_session *s, const uint8_t *f, size_t n, int64_t now) {
    if (!rec_files_reply(f,n,rf_live(s,now))) return false;
    if (f[12]!=8 || f[13]!=0 || memcmp(f+26,"\xc0\xa8\x4d\x04",4)) return true;
    const uint8_t *t=f+34;
    unsigned len=rf_u16(f+16);
    return s->port && f[33]==s->client && rf_u16(t+2)==s->port && len>=40 && len<=n-14 &&
        (t[12]>>4)>=5 && 20+4u*(t[12]>>4)<=len && rf_valid(f+14);
}

// Only a successful write to the Ethernet endpoint counts as a sent FIN.
static inline void rf_sent(struct rf_session *s, const uint8_t *f, size_t n) {
    if (!rf_active(s) || n<54 || f[12]!=8 || f[13] ||
        memcmp(f+26,"\xc0\xa8\x4d\x04",4)) return;
    const uint8_t *t=f+34;
    if (t[13]&4) { rf_close(s,RF_FAILED); return; }
    if (s->phase==RF_WAIT && (t[13]&0x3f)==18 && rf_u32(t+8)==s->syn+1u) {
        s->syn_ack=true;
        s->server_next=rf_u32(t+4)+1u;
    }
    if ((t[13]&17)==17 && s->guest_fin && rf_u32(t+8)==s->guest_end) {
        s->host_fin=true;
        s->host_end=rf_u32(t+4)+rf_data(t)+1u;
    }
}

// Call *after* slirp_input, never before the ACK has reached the TCP stack.
static inline void rf_delivered(struct rf_session *s, const uint8_t *f, size_t n) {
    if (!rf_active(s) || n<54 || f[12]!=8 || f[13] ||
        memcmp(f+30,"\xc0\xa8\x4d\x04",4)) return;
    const uint8_t *t=f+34;
    if (t[13]&4) { rf_close(s,RF_FAILED); return; }
    // slirp attaches its Unix peer on this ACK, not on the initial SYN.
    if (s->phase==RF_WAIT && (t[13]&16)) s->phase=RF_OPEN;
    if (s->host_fin && (t[13]&0x3f)==16 && !rf_data(t) &&
        rf_u32(t+4)==s->guest_end && rf_u32(t+8)==s->host_end) {
        s->acked=true;
        if (s->owner_done) rf_close(s,RF_CONFIRMED);
    }
}
