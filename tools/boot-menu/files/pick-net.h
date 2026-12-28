// SPDX-License-Identifier: MIT
// Explicit per-boot variant. No extra network listener or service.
#pragma once
#include <fcntl.h>
#include <sys/un.h>

#ifndef YUDI_FILES_TEST
#define PICK_BASE "/tmp/yudi-file-pick"
#else
#define PICK_BASE "."
#endif

// Open the root-only local handoff before the existing privilege drop.
// On failure preserve DHCP and keep file transfer disabled.
static bool pick_join(void) {
    struct sockaddr_un address={.sun_family=AF_UNIX,.sun_path=PICK_BASE "/owner"};
    int sock=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
    int dir=open(PICK_BASE "/work",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    struct ucred owner;
    socklen_t sz=sizeof(owner);
    bool ok=sock>=0 && dir>=0 && !connect(sock,(void *)&address,sizeof(address)) &&
        !getsockopt(sock,SOL_SOCKET,SO_PEERCRED,&owner,&sz) &&
        owner.uid==geteuid() && dup2(sock,3)==3 && dup2(dir,4)==4;
    if (sock>4 || (!ok && sock>=0)) close(sock);
    if (dir>4 || (!ok && dir>=0)) close(dir);
    return ok;
}

static uint8_t pending[ETH_FRAME_LEN];
static size_t pending_size;

// Probe a copy of the lease and TCP guard. Only a valid first SYN causes
// a claim. No TCP bytes enter slirp before the actual FILE-7 G reply.
static bool pick_hold(struct rf_loop *loop, const uint8_t *p, size_t n) {
    if (loop->control<0 || loop->generation || loop->state.phase!=RF_IDLE ||
        n<54 || n>sizeof(pending) || p[12]!=8 || p[13] ||
        memcmp(p+30,"\xc0\xa8\x4d\x04",4)) return false;
    if (pending_size) return true;
    int64_t at=rf_time();
    struct rf_session probe=loop->state;
    if (!rf_grant(&probe,at,at+1000) || !rf_input(&probe,p,n,false,false,at) ||
        !probe.port) return false;
    if (send(loop->control,"P",1,MSG_DONTWAIT|MSG_NOSIGNAL)!=1) return false;
    memcpy(pending,p,n);
    pending_size=n;
    return true;
}

static void pick_dispatch(struct rf_loop *loop, Slirp *guest) {
    if (!pending_size || (!loop->generation && loop->control>=0)) return;
    if (loop->state.phase==RF_WAIT &&
        rf_admit(loop,pending,pending_size,false,false)) {
        slirp_input(guest,pending,(int)pending_size);
        rf_delivered(&loop->state,pending,pending_size);
    }
    memset(pending,0,pending_size);
    pending_size=0;
}
