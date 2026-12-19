"""Create a real plugin root using the existing synthetic one-use window provider."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest


def program():
    shared = runpy.run_path(str(Path(__file__).with_name("test_window_handoff.py")))
    plugin = shared["PLUGIN"]
    text = (plugin / "XnuCpuMetalPlugin.mm").read_text()

    def section(begin, end):
        i = text.index(begin)
        return text[i:text.index(end, i)]

    runtime = shared["CASE"].split("int main(){", 1)[0]
    return plugin, runtime + r"""
#include <objc/runtime.h>
#include <memory>
#include <atomic>
#include <cstdio>
#define XR_RING 1
#define XR_XNU_MAP 1
#define os_log(...) ((void)0)
#define xcmTraceOn() false
#define MTLRegionMake2D(...) 1
#define xcmStartWallpaperUpload(...) nullptr
#define xcmStartTerminalProbe(...) nullptr
#define xcmFinishWallpaperUpload(...) ((void)0)
#define xcmFinishTerminalProbe(...) ((void)0)
#define xcmCompositionLockedSurface(...) XcmWitnessSurface{}
#define xcmCompositionReportSurface(...) ((void)0)
#define xm2v_texture_replace_region(...) (abort(),false)
using NSUInteger=size_t;
enum { MTLStorageModeShared=0, MTLStorageModeMemoryless=3, MTLResourceStorageModeShared=0,
       MTLTextureUsageShaderRead=1, MTLTextureUsagePixelFormatView=16, MTLTextureType2D=2,
       kXcmPlainBGRAIOSurface=0x42475241 };
struct XcmWallpaperUpload{}; struct XcmTerminalProbe{}; struct XcmWitnessSurface{};
struct Xm2vTextureDesc{};
struct Xm2vTexture{Xm2vBuffer *backing;};
static int fused,plain,planes,released,uploads,waits;
static bool failPlane,failBacking,failPair;
static Surface *bumpAfterPlane;
static auto *gXm2vDevice=&dev;
static bool xcmIsIdentitySwizzle(int v){return v==0;}
static void xcmFlushIOSurfaceWriter(IOSurfaceRef){++waits;}
static bool xcmCanUseSeededBGRA(IOSurfaceRef){return true;}
static bool xcmBeginSeededIOSurfaceAccess(IOSurfaceRef,bool){return true;}
static bool xcmEndSeededIOSurfaceAccess(IOSurfaceRef,bool){return true;}
struct Layout{void *base; size_t pitch;};
static Layout xcmSeededBGRALayout(IOSurfaceRef s,size_t,size_t){return{s->pixels.data(),pitch};}
static bool xcmIOSurfacePlaneLayout(IOSurfaceRef s,int,size_t,size_t,size_t,void**base,size_t*p){
    *base=s->pixels.data(); *p=pitch;return true;
}
static void* xm2v_buffer_contents(Xm2vBuffer *m){return m->memory.data();}
static void xm2v_buffer_did_modify_range(Xm2vBuffer*,size_t,size_t n){assert(n==len);++uploads;}
static void xm2v_texture_release(Xm2vTexture *t){assert(t->backing->memory.size()==len);delete t;++released;}
static Xm2vTexture *xm2v_buffer_new_iosurface_plane(Xm2vBuffer*m,Xm2vTextureDesc*,int,size_t p,bool){
    assert(p==pitch && m);++plain;
    if(failPlane)return nullptr;
    if(bumpAfterPlane){++bumpAfterPlane->seed;bumpAfterPlane->pixels[0]++;bumpAfterPlane=nullptr;}
    ++planes;return new Xm2vTexture{m};
}
static Xm2vTexture *xr_new_shared_plane(Xm2vDevice*,size_t bytes,const Xm2vTextureDesc*,size_t p,Xm2vBuffer**out){
    ++fused;assert(bytes==len && p==pitch && !*out);
    if(failPair)return nullptr;
    *out=new Xm2vBuffer; ++planes;return new Xm2vTexture{*out};
}
__attribute__((objc_root_class))
@interface Root { Class isa; }
+ (id)alloc;
- (id)copy;
@end
@implementation Root
+ (id)alloc{return class_createInstance(self,0);}
- (id)copy{return self;}
@end
@interface MTLTextureDescriptor:Root{
@public NSUInteger _usage,_textureType,_storageMode,_pixelFormat,_depth,_width,_height,_arrayLength,_mipmapLevelCount,_sampleCount;
}
@property NSUInteger usage,textureType,storageMode,pixelFormat,depth,width,height,arrayLength,mipmapLevelCount,sampleCount;
+ (instancetype)texture2DDescriptorWithPixelFormat:(NSUInteger)f width:(NSUInteger)x height:(NSUInteger)y mipmapped:(BOOL)m;
@end
@implementation MTLTextureDescriptor
@synthesize usage=_usage, textureType=_textureType, storageMode=_storageMode, pixelFormat=_pixelFormat;
@synthesize depth=_depth,width=_width,height=_height,arrayLength=_arrayLength,mipmapLevelCount=_mipmapLevelCount,sampleCount=_sampleCount;
+ (instancetype)texture2DDescriptorWithPixelFormat:(NSUInteger)f width:(NSUInteger)x height:(NSUInteger)y mipmapped:(BOOL)m{
    auto *d=[MTLTextureDescriptor alloc];d.pixelFormat=f;d.textureType=2;d.width=x;d.height=y;
    d.depth=d.sampleCount=d.mipmapLevelCount=d.arrayLength=1;return d;
}
@end
static void xcmFillTextureDesc(MTLTextureDescriptor*, Xm2vTextureDesc&){}
@interface XcmBuffer:Root { @public Xm2vBuffer *_handle;NSUInteger _length; }
- (id)initWithHandle:(Xm2vBuffer*)m device:(id)d options:(NSUInteger)o;
@end
@implementation XcmBuffer
- (id)initWithHandle:(Xm2vBuffer*)m device:(id)d options:(NSUInteger)o{
    if(failBacking){object_dispose(self);return nil;}
    _handle=m;_length=len;return self;
}
@end
@interface XcmTexture:Root {
@public
    id _device; IOSurfaceRef _iosurface; Xm2vTexture *_handle;
    XcmBuffer *_ringBacking,*_buffer,*_seededIOSurfaceBacking;
    XcmTexture *_windowSample;
    NSUInteger _width,_height,_usage,_textureType,_pixelFormat,_arrayLength,_sampleCount,_mipLevels,_iosurfacePlane,_bufferBytesPerRow;
    uint64_t _iosurfaceBackingGeneration,_iosurfaceMirrorGeneration;
    uint32_t _iosurfaceSeed; BOOL _iosurfaceSyncedIn,_iosurfaceIsYCbCrBacking;
}
- (id)initWithHandle:(Xm2vTexture*)t device:(id)d descriptor:(MTLTextureDescriptor*)q;
- (int)swizzle;
- (BOOL)syncFromIOSurfaceIfNeeded;
- (BOOL)recordIOSurfaceFreshnessAtSeed:(uint32_t)seed generation:(uint64_t)generation;
- (BOOL)isIOSurfaceFreshAtSeed:(uint32_t)seed generation:(uint64_t)generation;
- (BOOL)usesOrdinaryBGRAMirror;
@end
@implementation XcmTexture
- (id)initWithHandle:(Xm2vTexture*)t device:(id)d descriptor:(MTLTextureDescriptor*)q{
    _device=d;_handle=t;_width=q.width;_height=q.height;_textureType=q.textureType;_usage=q.usage;
    _pixelFormat=q.pixelFormat;_arrayLength=_sampleCount=_mipLevels=1;return self;
}
- (int)swizzle{return 0;}
""" + section("- (BOOL)isIOSurfaceFreshAtSeed:(uint32_t)seed generation:(uint64_t)generation {",
              "- (BOOL)prepareIOSurfaceRead {") + "\n@end\n" + section(
                  "static bool xcmWindowReadUsage(", "\n#endif\n\n@implementation XcmBuffer (LinearTextures)") + section(
                  "static XcmTexture *xcmNewSeededBGRAIOSurfaceTexture(", "static bool xcmCanShareX420(") + r"""
static void finish(XcmTexture *root){
    assert(root->_ringBacking->_handle==root->_handle->backing);
    xm2v_texture_release(root->_handle);
    xm2v_buffer_release(root->_ringBacking->_handle);
    if(root->_iosurface) CFRelease(root->_iosurface);
    object_dispose(root->_ringBacking);object_dispose(root);
}
int main(){
    Surface s;
    auto *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:bgra width:w height:h mipmapped:NO];
    d.usage=1|16;
    auto make=[&]{return xcmNewSeededBGRAIOSurfaceTexture(nil,d,&s,0);};
    auto publish=[&]{
        auto *owner=new Xm2vBuffer;owner->memory=s.pixels;
        XcmWindowPublication pub(&s,s.seed,generation,bgra,w,h,pitch);
        assert(pub.offer(owner));pub.announce();return owner;
    };
    auto *owner=publish();auto *t=make();
    assert(t && !fused && plain==1 && consumed==1 && t->_ringBacking->_handle==owner);
    assert(xcmWindowFragment(t)==t && waits==1 && !uploads);
    s.pixels[0]++;s.seed++;
    assert([t syncFromIOSurfaceIfNeeded] && uploads==1 && owner->memory[0]==s.pixels[0]);
    assert(xcmWindowFragment(t)==t && uploads==1 && !fused);
    finish(t);
    // A stale seed observed after allocation retains the buffer, not its freshness.
    bumpAfterPlane=&s;owner=publish();t=make();
    assert(t && !t->_iosurfaceSyncedIn && !fused);
    assert([t syncFromIOSurfaceIfNeeded] && uploads==2 && owner->memory[0]==s.pixels[0]);
    finish(t);
    // Without a valid grant build one buffer and one plane in one operation.
    t=make();assert(t && fused==1 && plain==2);
    owner=publish();auto *sample=xcmWindowFragment(t);
    assert(sample && sample!=t && sample->_handle->backing==owner);
    finish(sample);finish(t);
    owner=publish();d.usage=5;t=make();assert(t && pending==owner && fused==2);finish(t);
    d.usage=1;failPlane=true;assert(!make() && !pending && fused==2);failPlane=false;
    s.planes=1;t=make();assert(t && fused==3);finish(t);s.planes=0;
    failPair=true;assert(!make() && fused==4);failPair=false;
    failBacking=true;assert(!make() && fused==5);
    assert(planes==released && disposed==planes+1 && s.holds==1 && !s.locked);
    object_dispose(d);
    puts("adopt, stale refresh, delayed grant, write exclusion, non-window, release and fused failure OK");
}
"""


class WindowRoot(unittest.TestCase):
    def test_adopt(self):
        plugin, code = program()
        compiler = os.environ.get("CXX", "clang++")
        if not shutil.which(compiler):
            self.skipTest("Clang Objective-C++ required")
        flags = []
        if sys.platform != "darwin":
            if not shutil.which("gcc"):
                self.skipTest("GNU Objective-C runtime headers required")
            headers = subprocess.check_output(["gcc", "-print-file-name=include"], text=True).strip()
            if not (Path(headers) / "objc/runtime.h").is_file():
                self.skipTest("GNU Objective-C runtime headers required")
            # Clang can default to a newer GCC installation than the one
            # providing the GNU Objective-C headers on Ubuntu runners.
            runtime = subprocess.check_output(["gcc", "-print-file-name=libobjc.so"], text=True).strip()
            self.assertTrue(Path(runtime).is_absolute() and Path(runtime).is_file(),
                            "Install the Objective-C development library matching gcc")
            flags += ["-I", headers, "-L", str(Path(runtime).parent), "-fobjc-exceptions"]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "root"
            subprocess.run([compiler, "-std=c++20", "-I", str(plugin), *flags, "-x", "objective-c++",
                            "-", "-lobjc", "-o", str(exe), "-UNDEBUG"],
                           input=code, text=True, cwd=tmp, check=True, timeout=45)
            subprocess.run([str(exe)], cwd=tmp, check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
