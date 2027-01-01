// SPDX-License-Identifier: MIT
// In-process MEVideoDecoder adapter. Actual system discovery requires a provisioned extension.
#import <Foundation/Foundation.h>
#import <MediaExtension/MediaExtension.h>
#import <VideoToolbox/VideoToolbox.h>
#include <netinet/tcp.h>
#include "../link.h"
#include "heic.h"
#include <time.h>

static uint64_t nowus(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000; }
typedef void (^Done)(CVImageBufferRef,MEDecodeFrameStatus,NSError *);
static NSError *problem(NSInteger code) {
    return [NSError errorWithDomain:MediaExtensionErrorDomain code:code userInfo:nil];
}

static NSData *parameters(CMFormatDescriptionRef fmt) {
    if(!fmt || CMFormatDescriptionGetMediaSubType(fmt)!=kCMVideoCodecType_HEVC) return nil;
    CMVideoDimensions size=CMVideoFormatDescriptionGetDimensions(fmt);
    if(size.width!=WIDTH || size.height!=HEIGHT) return nil;
    NSMutableData *p=[NSMutableData data];
    for(unsigned i=0;i<3;i++) {
        size_t n=0,count=0;
        int length=0;
        const uint8_t *bytes=NULL;
        if(CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(fmt,i,&bytes,&n,&count,&length) ||
           length!=4 || count!=3 || n<2 || n>4096 || (bytes[0]>>1)!=32+i) return nil;
        [p appendBytes:"\0\0\0\1" length:4];
        [p appendBytes:bytes length:n];
    }
    return p;
}

@interface YDDecoder : NSObject<MEVideoDecoder>
-(instancetype)initWithFD:(int)fd mode:(unsigned)mode params:(NSData *)params
                    manager:(MEVideoDecoderPixelBufferManager *)manager;
-(BOOL)finish;
@end

@implementation YDDecoder {
    int _fd;
    unsigned _mode,_sent,_received;
    NSData *_params;
    CVPixelBufferPoolRef _pool;
    MEVideoDecoderPixelBufferManager *_manager;
    NSMutableArray *_pending;
    BOOL _failed;
}
-(instancetype)initWithFD:(int)fd mode:(unsigned)mode params:(NSData *)params
                    manager:(MEVideoDecoderPixelBufferManager *)manager {
    if(!(self=[super init])) {close(fd);return nil;}
    _fd=fd;_params=[params copy];_manager=manager;_mode=mode;
    _pending=[NSMutableArray new];
    const OSType format=mode==IMAGE?kCVPixelFormatType_420YpCbCr8BiPlanarFullRange:
                                      kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange;
    NSDictionary *attrs=@{(id)kCVPixelBufferPixelFormatTypeKey:@(format),
                          (id)kCVPixelBufferWidthKey:@(WIDTH),(id)kCVPixelBufferHeightKey:@(HEIGHT),
                          (id)kCVPixelBufferIOSurfacePropertiesKey:@{}};
    if(manager) manager.pixelBufferAttributes=attrs;
    else if(CVPixelBufferPoolCreate(NULL,NULL,(__bridge CFDictionaryRef)attrs,&_pool)) return nil;
    return self;
}
-(void)dealloc {
    if(_fd>=0) close(_fd);
    if(_pool) CVPixelBufferPoolRelease(_pool);
}
-(BOOL)isReadyForMoreMediaData { return !_failed && _pending.count<8; }
-(BOOL)contentHasInterframeDependencies { return NO; }
-(BOOL)canAcceptFormatDescription:(CMFormatDescriptionRef)desc {
    return [_params isEqualToData:parameters(desc)];
}
-(void)abortAll {
    _failed=YES;
    if(_fd>=0) {close(_fd); _fd=-1;}
    NSArray *jobs=[_pending copy];
    [_pending removeAllObjects];
    for(Done job in jobs) job(NULL,MEDecodeFrameNoStatus,problem(MEErrorInternalFailure));
}
-(BOOL)receiveOne {
    uint32_t h[4];
    if(!_pending.count || transfer(_fd,h,sizeof h,0) || ntohl(h[0])!=RESPONSE ||
       ntohl(h[1])!=_mode || ntohl(h[2])!=_received || ntohl(h[3])!=FRAME_SIZE) return NO;
    CVPixelBufferRef frame=NULL;
    if(_manager) frame=[_manager createPixelBufferAndReturnError:NULL];
    else if(CVPixelBufferPoolCreatePixelBuffer(NULL,_pool,&frame)) return NO;
    if(!frame) return NO;
    BOOL ok=CVPixelBufferGetPlaneCount(frame)==2 && CVPixelBufferGetWidth(frame)==WIDTH &&
            CVPixelBufferGetHeight(frame)==HEIGHT &&
            CVPixelBufferGetPixelFormatType(frame)==(_mode==IMAGE?kCVPixelFormatType_420YpCbCr8BiPlanarFullRange:kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange)
            && CVPixelBufferLockBaseAddress(frame,0)==kCVReturnSuccess;
    if(ok) {
        for(int p=0;p<2 && ok;p++) {
            size_t stride=CVPixelBufferGetBytesPerRowOfPlane(frame,p);
            size_t rows=CVPixelBufferGetHeightOfPlane(frame,p);
            uint8_t *dst=CVPixelBufferGetBaseAddressOfPlane(frame,p);
            if(!dst || stride<WIDTH || rows!=(size_t)(HEIGHT>>p)) {ok=NO;break;}
            if(stride==WIDTH) ok=!transfer(_fd,dst,rows*stride,0);
            else for(size_t i=0;i<rows && ok;i++) ok=!transfer(_fd,dst+i*stride,WIDTH,0);
        }
        if(CVPixelBufferUnlockBaseAddress(frame,0)) ok=NO;
    }
    if(ok) {
        Done cb=_pending.firstObject;
        [_pending removeObjectAtIndex:0];
        ++_received;
        cb(frame,MEDecodeFrameNoStatus,nil);
    }
    CVPixelBufferRelease(frame);
    return ok;
}
-(void)decodeFrameFromSampleBuffer:(CMSampleBufferRef)sample options:(MEDecodeFrameOptions *)opts
                 completionHandler:(Done)done {
    if(!self.isReadyForMoreMediaData || !sample || !CMSampleBufferDataIsReady(sample) ||
       CMSampleBufferGetNumSamples(sample)!=1 ||
       ![self canAcceptFormatDescription:CMSampleBufferGetFormatDescription(sample)]) {
        done(NULL,MEDecodeFrameNoStatus,problem(MEErrorUnsupportedFeature));return;
    }
    CMBlockBufferRef block=CMSampleBufferGetDataBuffer(sample);
    size_t n=block?CMBlockBufferGetDataLength(block):0;
    uint8_t h[6];
    if(n<6 || n>AU_MAX-_params.length || CMBlockBufferCopyDataBytes(block,0,sizeof h,h) ||
       be(h,4)!=n-4 || (h[4]>>1!=19 && h[4]>>1!=20)) {
        done(NULL,MEDecodeFrameNoStatus,problem(MEErrorParsingFailure));return;
    }
    if(opts.doNotOutputFrame) {done(NULL,MEDecodeFrameFrameDropped,nil);return;}
    uint8_t nalu[AU_MAX];
    memcpy(nalu,"\0\0\0\1",4);
    if(CMBlockBufferCopyDataBytes(block,4,n-4,nalu+4)) {
        done(NULL,MEDecodeFrameNoStatus,problem(MEErrorParsingFailure));return;
    }
    uint32_t header[]={htonl(REQUEST),htonl(_mode),htonl(_sent),htonl((uint32_t)(_params.length+n))};
    [_pending addObject:[done copy]];
    if(transfer(_fd,header,sizeof header,1) || transfer(_fd,(void*)_params.bytes,_params.length,1) ||
       transfer(_fd,nalu,n,1)) { [self abortAll];return; }
    _sent++;
    // Warm up the bounded V4L2 input queue, then retire one output for each new request.
    if(_pending.count>=6 && ![self receiveOne]) [self abortAll];
}
-(BOOL)finish {
    while(_pending.count) {
        if(![self receiveOne]) { [self abortAll]; break; }
    }
    return !_failed && _received==_sent;
}
@end
