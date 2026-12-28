// SPDX-License-Identifier: MIT
// One foreground action of the trusted local menu. No listener except the
// selected Unix socket inside the existing FILE-4 transaction. See REC-FILES.
#define _GNU_SOURCE
#include <stdbool.h>
static bool issue_grant(void);
static void revoke_grant(void);
#define YUDI_FILE_AUTHORITY
#define main run_exchange
#include "exchange.c"
#undef main
#include "flow.h"
#include <sys/file.h>

static uint32_t serial;
static bool issued, revoked, lost;

static bool pipe_end(int fd, int mode) {
    struct stat st;
    return !fstat(fd,&st) && S_ISFIFO(st.st_mode) && (fcntl(fd,F_GETFL)&O_ACCMODE)==mode;
}

static bool local_control(void) {
    int type;
    socklen_t n=sizeof(type);
    struct sockaddr_storage addr;
    socklen_t size=sizeof(addr);
    return !getsockopt(5,SOL_SOCKET,SO_TYPE,&type,&n) && type==SOCK_SEQPACKET &&
        !getpeername(5,(void *)&addr,&size) && addr.ss_family==AF_UNIX;
}

// Only one outstanding record. Drain even if the UI cancels during G: if the
// generation advanced we must revoke it before the endpoint can be reused.
static int command(char op, uint32_t generation, uint64_t until) {
    uint8_t msg[13]={op};
    for (int i=0;i<4;i++) msg[4-i]=(uint8_t)(generation>>(8*i));
    for (int i=0;i<8;i++) msg[12-i]=(uint8_t)(until>>(8*i));
    int64_t start=now();
    if (start==INT64_MAX ||
        send(5,msg,sizeof(msg),MSG_DONTWAIT|MSG_NOSIGNAL)!=(ssize_t)sizeof(msg)) goto fail;
    for (;;) {
        struct pollfd p={5,POLLIN,0};
        int64_t elapsed=now()-start;
        if (elapsed<0 || elapsed>=1500) goto fail;
        int rc=poll(&p,1,1500-(int)elapsed);
        if (rc<0 && errno==EINTR) continue;
        if (rc!=1 || p.revents!=POLLIN ||
            recv(5,msg,sizeof(msg),MSG_DONTWAIT|MSG_TRUNC)!=6 ||
            msg[0]!=op || msg[1]>RF_FAILED || rf_u32(msg+2)!=generation) goto fail;
        return msg[1];
    }
fail:
    // A late or malformed reply cannot be safely paired with the next file.
    // Disarm the shared file endpoint. The network loop keeps DHCP alive.
    lost=true;
    shutdown(5,SHUT_RDWR);
    return -1;
}

static void revoke_grant(void) {
    if (!issued || revoked || lost) return;
    if (command('X',serial,0)==RF_REVOKED) revoked=true;
    else {
        lost=true;
        shutdown(5,SHUT_RDWR);
    }
}

static bool issue_grant(void) {
    if (!wait_io(-1,0)) return false;
    int state=command('S',serial-1,0);
    if (state!=RF_IDLE && state!=RF_CONFIRMED && state!=RF_REVOKED && state!=RF_FAILED)
        return false;
    if (!wait_io(-1,0) || command('G',serial,(uint64_t)deadline)!=RF_WAIT) return false;
    issued=true;
    return true;
}

// Reporting D before the reply has reached slirp is fine. RF_CONFIRMED also
// requires FIN on both sides and the last ACK delivered to the protocol.
static bool finished(void) {
    if (!wait_io(-1,0)) return false;
    int state=command('D',serial,0);
    int delay=10;
    while (state==RF_DRAIN && wait_io(-1,0)) {
        struct pollfd cancel[]={{0,POLLIN,0},{5,POLLIN,0}};
        if (poll(cancel,2,delay)!=0 || !wait_io(-1,0)) return false;
        state=command('S',serial,0);
        if (delay<160) delay*=2;
    }
    return state==RF_CONFIRMED;
}

int main(int argc,char **argv) {
    // fd 0 approval/cancel, 3 selected read-only source or private directory,
    // 4 private UI grant pipe, 5 existing network owner, 6 private work dir.
    if (argc!=4 || getuid()==0 || getuid()!=geteuid() ||
        (strcmp(argv[1],"send") && strcmp(argv[1],"receive")) ||
        !*argv[3] || strspn(argv[3],"0123456789")!=strlen(argv[3])) return 2;
    unsigned long next=strtoul(argv[3],NULL,10);
    if (!next || next>UINT32_MAX) return 2;
    serial=(uint32_t)next;
    struct stat file,work;
    if (!pipe_end(0,O_RDONLY) || !pipe_end(4,O_WRONLY) || !local_control() ||
        !private_dir(6) || fstat(6,&work) || fstat(3,&file) ||
        (fcntl(3,F_GETFL)&O_ACCMODE)!=O_RDONLY ||
        (file.st_dev==work.st_dev && file.st_ino==work.st_ino) ||
        (!strcmp(argv[1],"send") ? !S_ISREG(file.st_mode) : !private_dir(3))) return 2;

    // A fresh open file description makes the lock effective even if the menu
    // inherited and re-used the same directory descriptor for both actions.
    int lock=openat(6,".",O_DIRECTORY|O_RDONLY|O_CLOEXEC);
    if (lock<0 || flock(lock,LOCK_EX|LOCK_NB) || fchdir(lock)) return 2;
    close(6);
    char *args[]={argv[0],argv[1],argv[2],NULL};
    int rc=run_exchange(3,args);
    if (issued && (!rc && finished())) {
        puts("FILE7 confirmed");
    } else if (issued) {
        if (!rc) rc=3; // already sent or published, unknown receipt
        revoke_grant();
        puts(rc==3 ? "FILE7 uncertain" : lost ? "FILE7 lost" : "FILE7 revoked");
    } else {
        puts(lost ? "FILE7 lost" : "FILE7 unused");
    }
    close(5);
    close(lock);
    return lost && rc!=3 ? 5 : rc;
}
