// SPDX-License-Identifier: MIT
// One in-flight access unit per socket. Wire values are network byte order.
#pragma once
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

enum { WIDTH=640, HEIGHT=384, FRAME_SIZE=WIDTH*HEIGHT*3/2,
       AU_MAX=65535, VIDEO_PORT=43791, DELIVERY_PORT=43790,
       REQUEST=0x59564431, RESPONSE=0x594e5631, VIDEO=1, IMAGE=2 };
static inline int transfer(int fd,void *p,size_t size,int writing) {
    uint8_t *b=p;
    while(size) {
        ssize_t n=writing ? write(fd,b,size) : read(fd,b,size);
        if(n<0 && errno==EINTR) continue;
        if(n<=0) return -1;
        size-=(size_t)n; b+=n;
    }
    return 0;
}
static inline int deadline(int fd) {
    struct timeval timeout={.tv_sec=12};
    return setsockopt(fd,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout) ||
           setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout);
}
static inline int endpoint(struct sockaddr_in6 *a,const char *host,const char *iface,int port) {
    memset(a,0,sizeof *a);
    a->sin6_family=AF_INET6; a->sin6_port=htons(port);
#ifdef __APPLE__
    a->sin6_len=sizeof *a;
#endif
    if(inet_pton(AF_INET6,host,&a->sin6_addr)!=1) return -1;
#ifdef REPLAY_ONLY
    (void)iface;
    return IN6_IS_ADDR_LOOPBACK(&a->sin6_addr)?0:-1;
#else
    a->sin6_scope_id=if_nametoindex(iface);
    return IN6_IS_ADDR_LINKLOCAL(&a->sin6_addr)&&a->sin6_scope_id ? 0:-1;
#endif
}
static inline size_t read_unit(const char *path,uint8_t *dst,size_t cap) {
    FILE *f=fopen(path,"rb");
    if(!f) return 0;
    size_t n=fread(dst,1,cap,f);
    int ok=!ferror(f) && feof(f) && n>16 && n<cap;
    fclose(f);
    return ok ? n:0;
}
