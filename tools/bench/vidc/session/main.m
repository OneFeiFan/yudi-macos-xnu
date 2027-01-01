// SPDX-License-Identifier: MIT
// Exercise the same CoreMedia format and compressed sample in VideoToolbox and our local adapter.
#include "decoder.m"

static CMSampleBufferRef makeSample(unsigned mode,unsigned i) {
    char name[32];
    if(mode==IMAGE) snprintf(name,sizeof name,"%u.heic",i);
    else snprintf(name,sizeof name,"1-%u.bin",i);
    uint8_t buf[AU_MAX+1],au[AU_MAX+1];
    unsigned bytes=read_unit(name,buf,sizeof buf);
    unsigned size=mode==IMAGE?extract(au,buf,bytes):bytes;
    if(!size) return NULL;
    const uint8_t *p=mode==IMAGE?au:buf;
    const uint8_t *sets[4]={NULL};
    size_t lengths[4]={0};
    unsigned count=0;
    for(unsigned j=0;j+4<=size;j++) {
        if(memcmp(p+j,"\0\0\0\1",4)) continue;
        if(count>=4) return NULL;
        sets[count++]=p+j+4;
        j+=3;
    }
    if(count!=4) return NULL;
    for(int j=0;j<4;j++) {
        const uint8_t *end=j==3?p+size:sets[j+1]-4;
        if(end-sets[j]<2) return NULL;
        lengths[j]=(size_t)(end-sets[j]);
    }
    CMVideoFormatDescriptionRef fmt=NULL;
    if(CMVideoFormatDescriptionCreateFromHEVCParameterSets(NULL,3,sets,lengths,4,NULL,&fmt)) return NULL;
    CMBlockBufferRef block=NULL;
    CMSampleBufferRef sample=NULL;
    uint32_t len=htonl((uint32_t)lengths[3]);
    size_t n=lengths[3]+4;
    CMSampleTimingInfo timing={CMTimeMake(1,30),CMTimeMake(i,30),kCMTimeInvalid};
    if(!CMBlockBufferCreateWithMemoryBlock(NULL,NULL,n,kCFAllocatorDefault,NULL,0,n,0,&block)) {
        if(!CMBlockBufferReplaceDataBytes(&len,block,0,4) &&
           !CMBlockBufferReplaceDataBytes(sets[3],block,4,n-4))
            CMSampleBufferCreateReady(NULL,block,fmt,1,1,&timing,1,&n,&sample);
        CFRelease(block);
    }
    CFRelease(fmt);
    return sample;
}

static void standard(CMSampleBufferRef sample) {
    VTDecompressionSessionRef session=NULL;
    CMVideoFormatDescriptionRef fmt=CMSampleBufferGetFormatDescription(sample);
    CFDictionaryRef ext=NULL;
    OSStatus info=VTCopyVideoDecoderExtensionProperties(fmt,&ext);
    OSStatus status=VTDecompressionSessionCreate(NULL,fmt,NULL,NULL,NULL,&session);
    __block int frames=0;
    int hardware=-1;
    if(!status) {
        CFTypeRef property=NULL;
        if(!VTSessionCopyProperty(session,kVTDecompressionPropertyKey_UsingHardwareAcceleratedVideoDecoder,
                                  NULL,&property) && property) {
            hardware=CFEqual(property,kCFBooleanTrue);
            CFRelease(property);
        }
        status=VTDecompressionSessionDecodeFrameWithOutputHandler(session,sample,0,NULL,
          ^(OSStatus err,VTDecodeInfoFlags flags,CVImageBufferRef img,CMTime pts,CMTime duration){
              if(!err && img) frames++;
          });
        VTDecompressionSessionWaitForAsynchronousFrames(session);
        VTDecompressionSessionInvalidate(session);
        CFRelease(session);
    }
    printf("YUDI_VT status=%d frames=%d hardware=%d supported=%d extension=%d query=%d\n",
           (int)status,frames,hardware,VTIsHardwareDecodeSupported(kCMVideoCodecType_HEVC),ext!=NULL,(int)info);
    if(ext) CFRelease(ext);
}
static BOOL pixels(CVImageBufferRef img,unsigned i) {
    if(!img || CVPixelBufferLockBaseAddress(img,kCVPixelBufferLock_ReadOnly)) return NO;
    int hits=0;
    for(int p=0;p<2;p++) {
        const uint8_t *b=CVPixelBufferGetBaseAddressOfPlane(img,p);
        size_t stride=CVPixelBufferGetBytesPerRowOfPlane(img,p);
        if(!b || stride<WIDTH) break;
        for(int y=16;y<(HEIGHT>>p);y+=32) for(int x=16;x<WIDTH;x+=32) {
            int value=p?128:(x<320?64+4*(int)i:176-4*(int)i)+(y<192?0:24);
            const uint8_t *q=b+y*stride+x;
            if(abs(q[0]-value)<=3 && (!p || abs(q[1]-128)<=3)) hits++;
        }
    }
    CVPixelBufferUnlockBaseAddress(img,kCVPixelBufferLock_ReadOnly);
    return hits==360;
}
static int run(const char *addr,const char *nic,unsigned mode) {
    struct sockaddr_in6 a;
    CMSampleBufferRef samples[8]={NULL};
    for(unsigned i=0;i<8;i++) if(!(samples[i]=makeSample(mode,i))) return 2;
    if(mode==VIDEO) standard(samples[0]);
    if(endpoint(&a,addr,nic,VIDEO_PORT)) return 3;
    int fd=socket(AF_INET6,SOCK_STREAM,0),on=1;
    if(fd<0 || deadline(fd) || connect(fd,(struct sockaddr*)&a,sizeof a)) return 4;
    setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&on,sizeof on);
    int nopipe=1;
    setsockopt(fd,SOL_SOCKET,SO_NOSIGPIPE,&nopipe,sizeof nopipe);
    YDDecoder *decoder=[[YDDecoder alloc] initWithFD:fd mode:mode
        params:parameters(CMSampleBufferGetFormatDescription(samples[0])) manager:nil];
    __block unsigned good=0;
    __block uint64_t first=0;
    if(!decoder) return 5;
    MEDecodeFrameOptions *options=[MEDecodeFrameOptions new];
    uint64_t start=nowus();
    for(unsigned i=0;i<8;i++) {
        [decoder decodeFrameFromSampleBuffer:samples[i] options:options completionHandler:
            ^(CVImageBufferRef img,MEDecodeFrameStatus flags,NSError *err) {
                if(!err && !flags && good==i && pixels(img,i)) {
                    if(!i) first=nowus()-start;
                    good++;
                } else fprintf(stderr,"mode=%u bad n=%u err=%ld\n",mode,i,(long)err.code);
            }];
        CFRelease(samples[i]);
    }
    BOOL ok=[decoder finish];
    printf("YUDI_ME mode=%u good=%u total=8 first_us=%llu all_us=%llu staging=0 pool=1\n",
           mode,good,(unsigned long long)first,(unsigned long long)(nowus()-start));
    return (ok && good==8) ? 0:6;
}
int main(int argc,char **argv) {
    if(argc!=3) return 64;
    setvbuf(stdout,NULL,_IOLBF,0);
    alarm(45);
    for(unsigned m=VIDEO;m<=IMAGE;m++) @autoreleasepool {
        int code=run(argv[1],argv[2],m);
        if(code) {fprintf(stderr,"session %u failed rc=%d\n",m,code);return code;}
    }
    return 0;
}
