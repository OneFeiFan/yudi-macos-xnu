// SPDX-License-Identifier: MIT
// Single unfragmented HEIC fixture only. No grid, alpha, HDR or item transforms.
#include "link.h"
#include <time.h>
#ifdef __APPLE__
#include <CoreVideo/CoreVideo.h>
#include <ImageIO/ImageIO.h>
#endif
#include "session/heic.h"
static int check(const uint8_t *base,size_t stride,int uv) {
    if(!base || stride<WIDTH) return -1;
    unsigned ok=0;
    for(unsigned y=16;y<(uv ? HEIGHT/2:HEIGHT);y+=32) {
        for(unsigned x=16;x<WIDTH;x+=32) {
            int target=uv ? 128 : (x<WIDTH/2?64:176)+(y<HEIGHT/2?0:24);
            const uint8_t *p=base+stride*y+x;
            if(abs(*p-target)>3 || (uv && abs(p[1]-128)>3)) return -1;
            ok++;
        }
    }
    return ok;
}
static int consume(uint8_t *frame,unsigned kind,uint64_t us) {
    int y,uv;
#ifdef __APPLE__
    CVPixelBufferRef cv=NULL;
    if(CVPixelBufferCreate(kCFAllocatorDefault,WIDTH,HEIGHT,
         kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,NULL,&cv)!=kCVReturnSuccess) return -1;
    if(CVPixelBufferGetPlaneCount(cv)!=2 || CVPixelBufferLockBaseAddress(cv,0)!=kCVReturnSuccess) {
        CVPixelBufferRelease(cv); return -1;
    }
    int checked[2]={-1,-1};
    for(unsigned p=0;p<2;p++) {
        size_t stride=CVPixelBufferGetBytesPerRowOfPlane(cv,p);
        uint8_t *plane=CVPixelBufferGetBaseAddressOfPlane(cv,p);
        if(!plane || stride<WIDTH || CVPixelBufferGetHeightOfPlane(cv,p)!=(HEIGHT>>p)) break;
        for(unsigned r=0;r<(HEIGHT>>p);r++)
            memcpy(plane+r*stride,frame+p*WIDTH*HEIGHT+r*WIDTH,WIDTH);
        checked[p]=check(plane,stride,p);
    }
    CVReturn unlocked=CVPixelBufferUnlockBaseAddress(cv,0);
    CVPixelBufferRelease(cv);
    if(unlocked!=kCVReturnSuccess) return -1;
    y=checked[0];uv=checked[1];
    const char *type="CVPixelBuffer";
#else
    y=check(frame,WIDTH,0);uv=check(frame+WIDTH*HEIGHT,WIDTH,1);
    const char *type="replay";
#endif
    printf("YUDI_FRAME mode=%u type=%s bytes=%d y=%d uv=%d roundtrip_us=%llu\n",
           kind,type,FRAME_SIZE,y,uv,(unsigned long long)us);
    return (y==240 && uv==120) ? 0:-1;
}
static uint64_t now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC,&ts);
    return (uint64_t)ts.tv_sec*1000000+ts.tv_nsec/1000;
}
static int decode(const char *addr,const char *iface,unsigned kind) {
    static uint8_t input[AU_MAX+1],unit[AU_MAX+1],frame[FRAME_SIZE];
    unsigned bytes=read_unit(kind==IMAGE?"test.heic":"test.hevc",input,sizeof input);
    if(!bytes) return 1;
    unsigned n=kind==IMAGE?extract(unit,input,bytes):bytes;
    struct sockaddr_in6 a;
    if(!n || endpoint(&a,addr,iface,VIDEO_PORT)) return 2;
    int fd=socket(AF_INET6,SOCK_STREAM,0);
    if(fd<0) return 3;
    uint32_t h[3]={htonl(REQUEST),htonl(kind),htonl(n)};
    uint64_t t=now();
    int err=deadline(fd) || connect(fd,(struct sockaddr *)&a,sizeof a) ||
            transfer(fd,h,sizeof h,1) || transfer(fd,kind==IMAGE?unit:input,n,1) ||
            transfer(fd,h,sizeof h,0) || ntohl(h[0])!=RESPONSE || ntohl(h[1])!=kind ||
            ntohl(h[2])!=FRAME_SIZE || transfer(fd,frame,FRAME_SIZE,0);
    close(fd);
    if(err) return 4;
    return consume(frame,kind,now()-t) ? 5 : 0;
}
int main(int argc,char **argv) {
    if(argc!=3) return 64;
    signal(SIGPIPE,SIG_IGN);
    alarm(45);
    int rc=0;
    for(unsigned kind=VIDEO;kind<=IMAGE;kind++) {
        int status=decode(argv[1],argv[2],kind);
        if(!status) continue;
        fprintf(stderr,"YUDI_DECODE_FAILED mode=%u stage=%d\n",kind,status);
        rc=status;
#ifdef __APPLE__
        if(kind==IMAGE) {
            CFURLRef url=CFURLCreateFromFileSystemRepresentation(NULL,(const UInt8 *)"test.heic",9,false);
            CGImageSourceRef src=url ? CGImageSourceCreateWithURL(url,NULL):NULL;
            CGImageRef img=src ? CGImageSourceCreateImageAtIndex(src,0,NULL):NULL;
            printf("YUDI_IMAGEIO_FALLBACK created=%d\n",img!=NULL);
            if(img) CGImageRelease(img);
            if(src) CFRelease(src);
            if(url) CFRelease(url);
        }
#endif
    }
    return rc;
}
