"""Test the XR_RING parent/view paths with synthetic IOSurface and GPU memory."""
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def program():
    plugin = (Path(__file__).resolve().parents[1] / 'source/xnulinux/gpu/xnu-cpu-metal/src/'
              'xnu-cpu-metal-bundle/XnuCpuMetalPlugin.mm')
    text = plugin.read_text()

    def block(start, stop, after=''):
        a = text.index(start,text.index(after))
        return text[a:text.index(stop,a)]

    declarations=block('@interface XcmTexture : XcmObject','- (void)syncToIOSurface;')
    init=block('- (instancetype)initWithHandle:(Xm2vTexture *)h','- (void)dealloc','@implementation XcmTexture\n')
    layout=block('static bool xcmIOSurfacePlaneLayout(', 'static uint64_t xcmCompositionEpoch() {')
    sync=block('- (void)setIOSurfaceYCbCrBackingGeneration:(uint64_t)generation {','- (id<MTLDevice>)device {')
    view=block('    XcmTexture *view = [[XcmTexture alloc] initWithHandle:vh','- (id<MTLTexture>)newTextureViewWithPixelFormat:')
    root=block('    XcmTexture *texture = [[XcmTexture alloc] initWithHandle:handle device:device descriptor:copy];','\n#else','static XcmTexture *xcmNewSeededBGRAIOSurfaceTexture(')
    fields='textureType pixelFormat width height depth mipmapLevelCount sampleCount arrayLength usage resourceOptions'.split()
    return r"""
#import <Foundation/Foundation.h>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <memory>
#include <vector>
#define XR_RING 1
@protocol MTLTexture @end
@interface XcmObject:NSObject @end
@implementation XcmObject @end
@interface MTLTextureDescriptor:NSObject {
""" + ''.join('NSUInteger _'+f+';' for f in fields)+'}\n'+''.join('@property NSUInteger '+f+';\n' for f in fields)+"""
@end
@implementation MTLTextureDescriptor
"""+''.join('@synthesize '+f+'=_'+f+';\n' for f in fields)+r"""
@end
using MTLTextureType=NSUInteger;using MTLPixelFormat=NSUInteger;using MTLTextureUsage=NSUInteger;
using MTLResourceOptions=NSUInteger;using MTLPurgeableState=NSUInteger;using OSType=uint32_t;
using MTLTextureSwizzleChannels=int;using Xm2vTexture=int;
enum { kXcmIdentitySwizzle=1, MTLPurgeableStateNonVolatile=2, MTLPixelFormatBGRA8Unorm=80,
       MTLPixelFormatBGRA8Unorm_sRGB=81, kIOSurfaceLockReadOnly=1,kIOReturnSuccess=0 };
static int mod,errors,publishes; static bool last;
struct Data {size_t w,h,p; bool planar; uint32_t seed; std::vector<uint8_t> cpu,gpu;};
using IOSurfaceRef=Data*;
@interface XcmBuffer:NSObject {@public Data *_handle; NSUInteger _length;}
@end
@implementation XcmBuffer @end
#define getprogname() "WindowServer"
#define IOSurfaceGetBaseAddress(a) ((void*)(a)->cpu.data())
#define IOSurfaceGetAllocSize(a) (a)->cpu.size()
#define IOSurfaceGetPlaneCount(a) ((a)->planar ? 1:0)
#define IOSurfaceGetPixelFormat(a) ((a)->planar?0x26424741u:0x42475241u)
#define IOSurfaceGetWidth(a) (a)->w
#define IOSurfaceGetHeight(a) (a)->h
#define IOSurfaceGetBytesPerRow(a) (a)->p
#define IOSurfaceGetWidthOfPlane(a,b) (a)->w
#define IOSurfaceGetHeightOfPlane(a,b) (a)->h
#define IOSurfaceGetBytesPerElementOfPlane(a,b) 4
#define IOSurfaceGetBaseAddressOfPlane(a,b) IOSurfaceGetBaseAddress(a)
#define IOSurfaceGetBytesPerRowOfPlane(a,b) (a)->p
#define IOSurfaceGetSeed(a) (a)->seed
static int IOSurfaceLock(Data*d,int mode,uint32_t*out){if(out)*out=d->seed;return 0;}
static int IOSurfaceUnlock(Data*d,int mode,uint32_t*out){if(!mode)d->seed++;if(out)*out=d->seed;return 0;}
#define CFRetain(x) ((void)0)
#define xcmPixelFormatBpp(x) 4
#define xcmFlushIOSurfaceWriter(x) ((void)0)
#define xcmIOSurfaceSameGeneration(x,y) ((x)==(y))
#define xcmIOSurfaceRecoveryGeneration() 1
#define xm2v_buffer_length(x) (x)->gpu.size()
#define xm2v_buffer_contents(x) ((void*)(x)->gpu.data())
#define xm2v_buffer_did_modify_range(...) (++mod)
#define xm2v_texture_get_bytes(...) (abort(),false)
#define xm2v_texture_replace_region(...) (abort(),false)
#define xm2v_texture_release(...) ((void)0)
#define xcmTraceOn() false
#define IOSurfaceGetID(surface) 1u
#define os_log_error(...) (++errors)
#define MTLRegionMake2D(...) 1
struct XcmWallpaperUpload{};struct XcmTerminalProbe{uint32_t seed;};struct XcmWitnessSurface{};
#define xcmStartTerminalProbe(...) nullptr
#define xcmStartWallpaperUpload(...) nullptr
#define xcmTerminalCopyAfter(...) ((void)0)
#define xcmFinishTerminalProbe(...) ((void)0)
#define xcmFinishWallpaperUpload(...) ((void)0)
#define xcmCompositionLockedSurface(...) XcmWitnessSurface{}
#define xcmCompositionReportSurface(w,event,seed,ok) do{last=(ok);if(last && !strcmp(event,"mirror-write")) ++publishes;}while(0)
""" +layout+declarations+"""
- (void)syncToIOSurface;
@end
@implementation XcmTexture
"""+init+sync+r"""
- (id<MTLTexture>)makeView:(MTLTextureDescriptor*)desc {
    NSRange levelRange=NSMakeRange(0,1),sliceRange=NSMakeRange(0,1);
    auto generation=xcmIOSurfaceRecoveryGeneration();
    Xm2vTexture *vh=_handle;const MTLTextureSwizzleChannels *effectiveSwizzle=nullptr;
"""+view+r"""
@end
static XcmTexture *makeRoot(MTLTextureDescriptor*copy,Data*surface,XcmBuffer*backing){
    auto desc=copy;id device=nil;static int dummy;Xm2vTexture *handle=&dummy;
    const auto layout=xcmSeededBGRALayout(surface,copy.width,copy.height);
    assert(layout.base && layout.pitch==surface->p);
"""+root+r"""
#endif
}
static void run(size_t w,size_t p,bool planar) {
    const size_t h=41;
    Data d{w,h,p,planar,2,std::vector<uint8_t>(p*h,0x11),std::vector<uint8_t>(p*h,0x44)};
    auto desc=[MTLTextureDescriptor new]; desc.width=w;desc.height=h;desc.pixelFormat=MTLPixelFormatBGRA8Unorm;
    auto b=[XcmBuffer new];b->_handle=&d;b->_length=p*h;
    auto base=makeRoot(desc,&d,b);assert(base->_buffer==nil && base->_ringBacking==b && base->_bufferBytesPerRow==p);
    int m=mod; assert([base syncFromIOSurfaceIfNeeded] && mod==m+1 && d.gpu[0]==0x11);
    if(p>w*4)assert(d.gpu[w*4]==0x44);
    desc.pixelFormat=MTLPixelFormatBGRA8Unorm_sRGB;
    auto v=(XcmTexture*)[base makeView:desc];
    assert(v->_buffer==nil && v->_ringBacking==b && v->_iosurface==&d);
    assert(v->_bufferBytesPerRow==p);
    assert([v syncFromIOSurfaceIfNeeded] && mod==m+1); // inherits current seed
    d.cpu[0]=0x22;d.seed++;
    bool loaded=[v syncFromIOSurfaceIfNeeded];
    assert(loaded && d.gpu[0]==0x22);
    bool accepted=[v prepareIOSurfaceRead];
    assert(accepted); // prepare is strict only for ordinary BGRA
    d.gpu[0]=0x33;int pub=publishes;
    [v syncToIOSurface];
    assert(last && publishes-pub==1 && d.cpu[0]==0x33);
    if(p>w*4)assert(d.cpu[w*4]==0x11 && d.gpu[w*4]==0x44);
    printf("fmt=%s w=%zu pitch=%zu viewPitch=%zu staleRead=%d prepare=%d publish=%d\n",
           planar?"&BGA":"BGRA",w,p,(size_t)v->_bufferBytesPerRow,loaded,accepted,last);
    // Original object's write works. Bad pitch must remain rejected even after fix.
    [base syncToIOSurface];assert(last && d.cpu[0]==0x33);
    assert(![v copyRingRows:d.cpu.data() pitch:p+4 publish:NO]);
    // A plain MTLBuffer-backed view already inherits its row stride.
    auto publicTex=[[XcmTexture alloc] initWithHandle:base->_handle device:nil descriptor:desc];
    publicTex->_buffer=b;publicTex->_bufferBytesPerRow=p;
    auto pubView=(XcmTexture*)[publicTex makeView:desc];assert(pubView->_bufferBytesPerRow==p && !pubView->_ringBacking);
}
int main(){@autoreleasepool{run(64,256,false);run(67,320,false);run(67,320,true);assert(errors==0);}}
"""


class TextureViewStride(unittest.TestCase):
    def test_view_read_and_publish(self):
        source = program()
        if sys.platform == 'darwin':
            flags = ['-framework', 'Foundation']
        elif os.environ.get('YUDI_GNUSTEP_FLAGS'):
            flags = shlex.split(os.environ['YUDI_GNUSTEP_FLAGS'])
        else:
            self.skipTest('Requires Apple Foundation or YUDI_GNUSTEP_FLAGS')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'view.mm'
            src.write_text(source)
            exe = src.with_suffix('')
            subprocess.run([os.environ.get('CXX', 'clang++'), '-std=c++20', '-O1', str(src),
                            '-o', str(exe), *flags, '-UNDEBUG'], cwd=tmp, check=True, timeout=45)
            subprocess.run([str(exe)], cwd=tmp, check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
