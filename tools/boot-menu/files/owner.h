// SPDX-License-Identifier: MIT
// Control records are trusted, inherited SOCK_SEQPACKET only. No filenames,
// tokens or commands may be supplied from a network packet.
#pragma once
#include "flow.h"
#include <sys/socket.h>
#include <sys/stat.h>

#include <arpa/inet.h>
#include <time.h>
#include <unistd.h>
#include <slirp/libslirp.h>

#define RF_SOCKET "selected.sock"

struct rf_loop {
    dev_t device;
    ino_t inode;
    struct rf_session state;
    uint32_t generation;
    int control;
};
static inline int64_t rf_time(void) {
    struct timespec t;
    return clock_gettime(CLOCK_BOOTTIME,&t) ? -1 :
        (int64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
}
static inline bool rf_attach(struct rf_loop *loop, Slirp *slirp, int owner, int dir) {
    struct stat st;
    struct in_addr addr;
    int type=0;
    socklen_t size=sizeof(type);
    struct sockaddr_storage peer;
    socklen_t n=sizeof(peer);
    if (getsockopt(owner,SOL_SOCKET,SO_TYPE,&type,&size) ||
        type!=SOCK_SEQPACKET || getpeername(owner,(void *)&peer,&n) ||
        peer.ss_family!=AF_UNIX || fstat(dir,&st) || !S_ISDIR(st.st_mode) ||
        st.st_uid!=geteuid() || (st.st_mode&0777)!=0700 || fchdir(dir) ||
        !inet_pton(AF_INET,REC_FILES_ALIAS,&addr) ||
        slirp_add_unix(slirp,RF_SOCKET,&addr,REC_FILES_PORT)) return false;
    // Register once, guarded in BOTH directions until slirp_cleanup().
    // The owner supplies a fresh private directory for each network epoch.
    *loop=(struct rf_loop){.control=owner};
    return true;
}

// Status codes in the second byte are rf_phase numbers. Reply immediately to
// each owner operation. Unknown, stale, truncated or lost control fails closed.
// Request: opcode | big-endian strictly increasing lease id | absolute expiry.
// Expiry is zero except on grants. Reply: opcode | phase | current lease id.
static inline bool rf_control(struct rf_loop *loop) {
    uint8_t b[13];
    struct rf_session *s=&loop->state;
    if (recv(loop->control,b,sizeof(b),MSG_DONTWAIT|MSG_TRUNC)!=sizeof(b)) goto fail;
    uint32_t id=rf_u32(b+1);
    int64_t end=(int64_t)(((uint64_t)rf_u32(b+5)<<32)|rf_u32(b+9));
    int64_t now=rf_time();
    rf_live(s,now);
    if (b[0]=='G') {
        struct stat st;
        if (!id || id<=loop->generation || lstat(RF_SOCKET,&st) ||
            !S_ISSOCK(st.st_mode) || st.st_uid!=geteuid() || (st.st_mode&077) ||
            !rf_grant(s,now,end)) goto fail;
        loop->device=st.st_dev;
        loop->inode=st.st_ino;
        loop->generation=id;
    } else {
        if (end || id!=loop->generation) goto fail;
        switch (b[0]) {
        case 'D': if (!rf_done(s,now)) goto fail; break;
        case 'X': rf_close(s,RF_REVOKED); break;
        case 'S': break;
        default: goto fail;
        }
    }
    b[1]=s->phase;
    uint32_t value=htonl(loop->generation);
    memcpy(b+2,&value,4);
    if (send(loop->control,b,6,MSG_DONTWAIT|MSG_NOSIGNAL)==6) return true;
fail:
    rf_close(s,RF_FAILED);
    return false;
}
static inline uint32_t rf_timeout(struct rf_session *s,uint32_t old_ms) {
    int64_t now=rf_time();
    if (!rf_live(s,now)) return old_ms;
    int64_t left=s->until-now;
    return left<old_ms ? (uint32_t)left : old_ms;
}

// A grant holder may exit between SYN and the first ACK. Never attach a
// different helper to that old handshake. The trusted owner also serializes
// helpers and waits for an X reply plus child exit before starting another.
static inline bool rf_admit(struct rf_loop *loop, const uint8_t *f, size_t n,
                            bool online, bool bootstrap) {
    struct rf_session *s=&loop->state;
    if (!rf_input(s,f,n,online,bootstrap,rf_time())) return false;
    if (s->phase==RF_WAIT && n>=54 && f[12]==8 && !f[13] &&
        !memcmp(f+30,"\xc0\xa8\x4d\x04",4) && (f[47]&16) && !(f[47]&4)) {
        struct stat st;
        if (lstat(RF_SOCKET,&st) || !S_ISSOCK(st.st_mode) ||
            st.st_dev!=loop->device || st.st_ino!=loop->inode) {
            rf_close(s,RF_FAILED);
            return false;
        }
    }
    return true;
}
