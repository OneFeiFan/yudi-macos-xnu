// SPDX-License-Identifier: MIT
// One bounded multi-frame queue per connection. Only allow the local conformance corpus.
#include "../link.h"
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <sys/stat.h>
#define VIDC_WORKER
#ifndef REPLAY_ONLY
#include "../vidc-test.c"
#else
static void check(int ok,const char *reason) {
    if(!ok) { fprintf(stderr,"%s\n",reason); exit(2); }
}
#endif

enum { COUNT=8 };
static void receive_au(int fd,unsigned index,unsigned mode,void *buf,size_t capacity,unsigned *bytes) {
    uint32_t h[4];
    check(!transfer(fd,h,sizeof h,0),"read AU header");
    unsigned n=ntohl(h[3]);
    check(ntohl(h[0])==REQUEST && ntohl(h[1])==mode && ntohl(h[2])==index &&
          n>16 && n<=AU_MAX && n<=capacity,"invalid AU header");
    char name[32]; snprintf(name,sizeof name,"%u-%u.bin",mode,index);
    uint8_t approved[AU_MAX+1];
    check(read_unit(name,approved,sizeof approved)==n && !transfer(fd,buf,n,0) &&
          !memcmp(approved,buf,n),"unrecognized sample");
    *bytes=n;
}

static int deliver(int fd,unsigned mode,unsigned index,void *base) {
    uint32_t reply[]={htonl(RESPONSE),htonl(mode),htonl(index),htonl(FRAME_SIZE)};
    return transfer(fd,reply,sizeof reply,1) || transfer(fd,base,FRAME_SIZE,1);
}

#ifndef REPLAY_ONLY
static void queue_input(int fd,unsigned index,unsigned mode,unsigned slot) {
    struct mem *m=&src.mem[slot];
    unsigned bytes;
    data_sync(m,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);
    receive_au(fd,index,mode,m->ptr,src.size,&bytes);
    data_sync(m,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);
    struct v4l2_plane p={.m.fd=m->fd,.length=src.size,.bytesused=bytes};
    struct v4l2_buffer b={.type=src.type,.index=slot,.memory=V4L2_MEMORY_DMABUF,
                           .length=1,.m.planes=&p,.timestamp={.tv_usec=(index+1)*33000}};
    if(call(dev,VIDIOC_QBUF,&b)<0) fail("input");
}

static int output(int fd,unsigned index,unsigned mode,int *change) {
    struct v4l2_plane p={0};
    struct v4l2_buffer b={.type=dst.type,.memory=V4L2_MEMORY_DMABUF,.length=1,.m.planes=&p};
    if(call(dev,VIDIOC_DQBUF,&b)<0) {
        if(errno==EAGAIN) return 0;
        fail("capture");
    }
    check(!(b.flags&V4L2_BUF_FLAG_ERROR) && b.index<dst.count,"bad output buffer");
    if(*change && !p.bytesused && (b.flags&V4L2_BUF_FLAG_LAST)) {
        *change=0;
        reconfigure();
        puts("YUDI_SEQUENCE ready");
        return 0;
    }
    check(dst.stride==WIDTH && p.data_offset<=p.bytesused &&
          p.bytesused-p.data_offset==FRAME_SIZE && p.bytesused<=dst.size,"unsupported capture layout");
    struct mem *m=&dst.mem[b.index];
    data_sync(m,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);
    // The socket consumes the two planes before QBUF. No intermediate NV12 image.
    int err=deliver(fd,mode,index,(uint8_t*)m->ptr+p.data_offset);
    data_sync(m,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);
    check(!err,"guest gone");
    printf("YUDI_OUTPUT mode=%u n=%u slot=%u ts=%ld flags=%#x\n",mode,index,b.index,(long)b.timestamp.tv_usec,b.flags);
    if(index+1<COUNT) queue_one(&dst,b.index,0);
    return 1;
}
#endif

static void run(int fd,unsigned mode) {
#ifdef REPLAY_ONLY
    static uint8_t frame[FRAME_SIZE];
    uint8_t input[AU_MAX+1];
    for(unsigned i=0;i<COUNT;i++) {
        unsigned n;
        receive_au(fd,i,mode,input,sizeof input,&n);
        char name[32]; snprintf(name,sizeof name,"%u-%u.raw",mode,i);
        FILE *fp=fopen(name,"rb");
        check(fp && fread(frame,1,FRAME_SIZE,fp)==FRAME_SIZE,"reference");
        fclose(fp);
        check(!deliver(fd,mode,i,frame),"send");
    }
#else
    vidc_start("/dev/video32",mode==IMAGE,1);
    unsigned queued=0,returned=0,recycled=0;
    int changed=0;
    while(queued<COUNT && queued<src.count) {
        queue_input(fd,queued,mode,queued);
        queued++;
    }
    // DQBUF on the input side may precede the first decoded frame. Never
    // block on AU #7 while the peer is waiting for frame #1 before sending it.
    int available=-1;
    while(returned<COUNT) {
        struct pollfd pair[2]={
            {.fd=dev,.events=POLLIN|POLLPRI|(queued<COUNT && available<0?POLLOUT:0)},
            {.fd=available>=0?fd:-1,.events=POLLIN}
        };
        int events;
        do events=poll(pair,2,2800); while(events<0 && errno==EINTR);
        check(events>0,"codec timeout");
        struct pollfd f=pair[0];
        if(f.revents&POLLPRI) {
            struct v4l2_event e={0};
            if(call(dev,VIDIOC_DQEVENT,&e)<0) fail("event");
            if(e.type==V4L2_EVENT_SOURCE_CHANGE) changed=1;
        }
        if(f.revents&POLLIN) returned+=output(fd,returned,mode,&changed);
        if(queued<COUNT && (f.revents&POLLOUT)) {
            struct v4l2_plane p={0};
            struct v4l2_buffer b={.type=src.type,.memory=V4L2_MEMORY_DMABUF,.length=1,.m.planes=&p};
            if(call(dev,VIDIOC_DQBUF,&b)==0) {
                check(b.index<src.count && !(b.flags&V4L2_BUF_FLAG_ERROR),"bad input return");
                available=(int)b.index;
            } else if(errno!=EAGAIN) fail("input return");
        }
        if(available>=0 && (pair[1].revents&POLLIN)) {
            queue_input(fd,queued++,mode,(unsigned)available);
            available=-1;
            recycled++;
        }
        check(!(pair[1].revents&(POLLERR|POLLHUP|POLLNVAL)),"peer stopped");
        check(!(f.revents&(POLLERR|POLLHUP|POLLNVAL)),"device stopped");
    }
    printf("YUDI_SESSION mode=%u opens=1 queued=%u returned=%u recycled=%u staging=0\n",
           mode,queued,returned,recycled);
#endif
}

int main(int argc,char **argv) {
    if(argc!=2) return 64;
    setvbuf(stdout,NULL,_IOLBF,0);
    alarm(180);signal(SIGPIPE,SIG_IGN);
    int s=socket(AF_INET6,SOCK_STREAM,0),one=1;
    struct sockaddr_in6 a;
    check(s>=0 && !endpoint(&a,argv[1],"xnu0",VIDEO_PORT),"link local");
#ifndef REPLAY_ONLY
    check(!setsockopt(s,SOL_SOCKET,SO_BINDTODEVICE,"xnu0",5),"bind interface");
#endif
    check(!setsockopt(s,SOL_SOCKET,SO_REUSEADDR,&one,sizeof one) &&
          !bind(s,(struct sockaddr*)&a,sizeof a) && !listen(s,1),"listen");
    puts("YUDI_SESSION_READY");
    for(unsigned mode=VIDEO;mode<=IMAGE;mode++) {
        int fd=accept(s,NULL,NULL);
        check(fd>=0 && !deadline(fd),"connection");
        setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&one,sizeof one);
        int pid=fork();
        check(pid>=0,"fork");
        if(!pid) { close(s); alarm(25); run(fd,mode);close(fd);return 0; }
        close(fd);
        int status;
        check(waitpid(pid,&status,0)==pid && status==0,"decoder exit");
    }
    close(s);
    return 0;
}
