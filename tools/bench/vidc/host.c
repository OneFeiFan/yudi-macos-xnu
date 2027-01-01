// SPDX-License-Identifier: MIT
// Ephemeral point-to-point fixture server. No arbitrary payload reaches VIDC.
#include "link.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <poll.h>
#ifndef REPLAY_ONLY
int vidc_decode(const char *, int, const uint8_t *, unsigned, uint8_t *);
#endif

static int serve(int fd) {
    uint32_t h[3];
    uint8_t reference[AU_MAX+1],unit[AU_MAX+1];
    static uint8_t picture[FRAME_SIZE];
    if(transfer(fd,h,sizeof h,0) || ntohl(h[0])!=REQUEST) return 1;
    unsigned kind=ntohl(h[1]),n=ntohl(h[2]);
    if((kind!=IMAGE && kind!=VIDEO) || !n || n>AU_MAX) return 2;
    const char *test=kind==IMAGE?"image.annexb":"test.hevc";
    if(read_unit(test,reference,sizeof reference)!=n ||
       transfer(fd,unit,n,0) || memcmp(unit,reference,n)) return 3;
#ifdef REPLAY_ONLY
    FILE *f=fopen("input.yuv","rb");
    if(!f || fread(picture,1,sizeof picture,f)!=sizeof picture) return 4;
    fclose(f);
#else
    if(vidc_decode("/dev/video32",kind==IMAGE,unit,n,picture)) return 4;
#endif
    uint32_t reply[]={htonl(RESPONSE),htonl(kind),htonl(FRAME_SIZE)};
    if(transfer(fd,reply,sizeof reply,1) || transfer(fd,picture,sizeof picture,1)) return 5;
    printf("YUDI_BRIDGE mode=%u sent=%u bytes=%u\n",kind,n,FRAME_SIZE);
    return 0;
}
static int deliver(int fd) {
    int f=open("guest.tgz",O_RDONLY|O_NOFOLLOW);
    struct stat st;
    if(f<0 || fstat(f,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 ||
       st.st_size>2*1024*1024) return 6;
    uint8_t block[16384];
    for(off_t left=st.st_size;left>0;) {
        ssize_t n=read(f,block,sizeof block);
        if(n<=0 || transfer(fd,block,n,1)) return 7;
        left-=n;
    }
    close(f);
    printf("YUDI_DELIVERY sent=%ld\n",(long)st.st_size);
    return 0;
}
int main(int argc,char **argv) {
    if(argc!=3 || (strcmp(argv[1],"decode") && strcmp(argv[1],"deliver"))) return 64;
    setvbuf(stdout,NULL,_IOLBF,0);
    int send_file=!strcmp(argv[1],"deliver");
    int port=send_file?DELIVERY_PORT:VIDEO_PORT;
    signal(SIGPIPE,SIG_IGN);
    struct sockaddr_in6 a;
    if(endpoint(&a,argv[2],"xnu0",port)) return 65;
    int s=socket(AF_INET6,SOCK_STREAM,0),one=1;
    if(s<0 || setsockopt(s,IPPROTO_IPV6,IPV6_V6ONLY,&one,sizeof one) ||
       setsockopt(s,SOL_SOCKET,SO_REUSEADDR,&one,sizeof one)) return 66;
#ifndef REPLAY_ONLY
    if(setsockopt(s,SOL_SOCKET,SO_BINDTODEVICE,"xnu0",5)) return 67;
#endif
    if(bind(s,(struct sockaddr *)&a,sizeof a) || listen(s,1)) {perror("listen");return 68;}
    alarm(180);
    printf("YUDI_LINK_READY port=%d\n",port);
    for(int i=0;i<(send_file?1:2);i++) {
        int fd=accept(s,NULL,NULL);
        if(fd<0 || deadline(fd)) return 69;
        // Fresh decoder state for each codec. Close the device on process exit.
        pid_t pid=fork();
        if(pid<0) return 70;
        if(!pid) {
            close(s); alarm(25);
            int rc=send_file?deliver(fd):serve(fd);
            close(fd); return rc;
        }
        close(fd);
        int status=0;
        if(waitpid(pid,&status,0)!=pid || status) {
            fprintf(stderr,"YUDI_LINK_ERROR status=%d\n",status);
            return 71;
        }
    }
    close(s);
    return 0;
}
