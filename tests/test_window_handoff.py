"""Offline lifecycle coverage for the XR_RING BGRA producer and reader.

Uses the actual plugin header with a single-entry fake backend. The native
DMA-BUF import and actual cross-process IOSurface side are separate checks.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


PLUGIN = (Path(__file__).resolve().parents[1] /
          "source/xnulinux/gpu/xnu-cpu-metal/src/xnu-cpu-metal-bundle")

CASE = r"""
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <vector>
#include "iosurface-freshness.h"

using Bytes=std::vector<uint8_t>;
constexpr uint32_t bgra=80, srgb=81;
constexpr int MTLPixelFormatBGRA8Unorm=bgra, MTLPixelFormatBGRA8Unorm_sRGB=srgb;
constexpr size_t w=67, h=41, pitch=320, len=h*pitch;
struct Data { Bytes data; int type=1; };
using CFDataRef=const Data*;
using CFStringRef=const char*;
using CFTypeRef=const void*;
#define CFSTR(x) (x)
constexpr int kCFAllocatorDefault=0;
static Data *CFDataCreate(int,const uint8_t*p,size_t n){return new Data{Bytes(p,p+n)};}
static int CFDataGetTypeID(){return 1;}
static int CFGetTypeID(CFTypeRef v){return static_cast<CFDataRef>(v)->type;}
static auto CFDataGetBytePtr(CFDataRef v){return v->data.data();}
static auto CFDataGetLength(CFDataRef v){return v->data.size();}
static void CFRelease(CFTypeRef v){delete static_cast<CFDataRef>(v);}
struct Surface {
    uint32_t sid=11, seed=101, planes=0, fmt=0x42475241;
    int holds=1; bool locked=false, failLock=false, race=false, loss=false;
    Data prop; Bytes pixels=Bytes(len,0x35);
};
using IOSurfaceRef=Surface*;
static void CFRetain(Surface*s){++s->holds;}
static void CFRelease(Surface*s){--s->holds;}
#define IOSurfaceGetID(s) ((s)->sid)
#define IOSurfaceGetSeed(s) ((s)->seed)
#define IOSurfaceGetWidth(s) w
#define IOSurfaceGetHeight(s) h
#define IOSurfaceGetPixelFormat(s) ((s)->fmt)
#define IOSurfaceGetPlaneCount(s) ((s)->planes)
#define IOSurfaceGetBytesPerElement(s) 4
#define IOSurfaceGetBytesPerRow(s) ::pitch
#define IOSurfaceGetAllocSize(s) ((s)->pixels.size())
#define IOSurfaceGetBaseAddress(s) ((s)->pixels.data())
static uint64_t generation=9;
static uint64_t xcmIOSurfaceRecoveryGeneration(){return generation;}
constexpr int kIOSurfaceLockReadOnly=1,kIOReturnSuccess=0;
static int IOSurfaceLock(Surface*s,int f,uint32_t*seed) {
    assert(f==1 && !s->locked);
    if(s->failLock)return 1;
    s->locked=true; *seed=s->seed;return 0;
}
static int IOSurfaceUnlock(Surface*s,int f,uint32_t*seed) {
    assert(f==1 && s->locked); s->locked=false;
    if(s->race)++s->seed;
    if(s->loss)++generation;
    *seed=s->seed;return 0;
}
static void IOSurfaceSetValue(Surface*s,CFStringRef,CFDataRef v){s->prop=*v;}
static CFTypeRef IOSurfaceCopyValue(Surface*s,CFStringRef){
    return s->prop.data.empty()?nullptr:new Data(s->prop);
}
// Only the test fixture needs portable, deterministic distinct records.
static void test_record(void *out,size_t n) { static int value=1; memset(out,value++,n); }
#define arc4random_buf test_record
#define getprogname() "WindowServer"
struct Xm2vDevice{} dev;
struct Xm2vBuffer {Bytes memory=Bytes(len,0x35);};
static int disposed=0;
static void xm2v_buffer_release(Xm2vBuffer*b){ ++disposed;delete b; }
static auto xm2v_buffer_length(Xm2vBuffer*b){return b->memory.size();}
#include "xr-window-handoff.h"
static uint64_t a,b;
static bool alive=true,producer=false;
static int consumed=0;
static Xm2vBuffer *pending=nullptr;
extern "C" bool xr_surface_publish(Xm2vBuffer*src,uint64_t hi,uint64_t lo,
                                     uint64_t n,uint64_t row,uint64_t p,uint64_t rows) {
    assert(n==len && row==w*4 && p==pitch && rows==h);
    if(!alive)return false;
    a=hi; b=lo; pending=src;
    return true;
}
extern "C" Xm2vBuffer *xr_surface_consume(Xm2vDevice*,uint64_t hi,uint64_t lo,
                                         uint64_t n,const void *base,uint64_t row,
                                         uint64_t p,uint64_t rows) {
    assert(n==len && row==w*4 && p==pitch && rows==h);
    if(!alive || producer || !pending || hi!=a || lo!=b) return nullptr;
    auto *src=pending; pending=nullptr;
    for(size_t i=0;i<rows;i++){
        if(memcmp(src->memory.data()+i*p,static_cast<const uint8_t*>(base)+i*p,row))return nullptr;
    }
    ++consumed;
    return src;
}
int main(){
    Surface s;
    XcmWindowRecord state{};
    auto take=[&](int fmt=bgra, size_t stride=pitch){
        auto *r=xcmConsumeWindow(&dev,&s,fmt,w,h,stride,state);
        assert(!s.locked);return r;
    };
    assert(xcmWindowServerProcess() && !take());
    auto *owner=new Xm2vBuffer;
    auto publish=[&](){
        XcmWindowPublication pub(&s,s.seed,generation,bgra,w,h,pitch);
        const auto prior=s.seed;
        assert(s.holds==2 && pub.offer(owner));
        pub.announce();
        assert(s.seed==prior && !s.prop.data.empty());
    };
    {
        XcmWindowPublication stale(&s,s.seed,generation,bgra,w,h,pitch);
        ++s.seed;
        assert(!stale.offer(owner));
        XcmWindowPublication wrong(&s,s.seed,generation,bgra,w,h,pitch);
        owner->memory.resize(len+1);
        assert(!wrong.offer(owner)); owner->memory.resize(len);
        alive=false;assert(!wrong.offer(owner));alive=true;
    }
    producer=true; publish(); assert(s.holds==1 && !take());
    producer=false;
    auto prop=s.prop;
    s.prop.data.clear(); assert(!take());s.prop=prop;
    s.prop.type=3; assert(!take());s.prop=prop;
    s.prop.data.pop_back(); assert(!take());s.prop=prop;
    s.prop.data[0]^=0x33;assert(!take());s.prop=prop;
    ++s.sid;assert(!take());--s.sid;
    s.failLock=true;assert(!take());s.failLock=false;
    s.planes=1;assert(!take());s.planes=0;
    assert(!take(srgb) && !take(bgra,pitch-1));
    // The row padding belongs to the CPU and must not be consumed as pixels.
    s.pixels[w*4]=0xef;
    auto *borrowed=take();
    assert(borrowed==owner && !take() && consumed==1);
    // Late reader keeps its original immutable allocation across a rewrite.
    owner=new Xm2vBuffer; ++s.seed;
    s.pixels[0]=owner->memory[0]=0x70;
    assert(!take());publish();
    assert(memcmp(prop.data.data(),s.prop.data.data(),16)!=0);
    assert(borrowed->memory[0]==0x35 && s.pixels[0]==0x70);
    xm2v_buffer_release(borrowed);
    s.pixels[w*4-1]^=1; assert(!take());s.pixels[w*4-1]^=1;
    publish();++generation;assert(!take());
    publish();++s.seed;assert(!take());
    publish();alive=false;assert(!take());alive=true;
    publish();s.race=true;assert(!take() && disposed==2);s.race=false;
    owner=new Xm2vBuffer; owner->memory[0]=0x70;
    publish();s.loss=true;assert(!take() && disposed==3);
    assert(!s.locked && s.holds==1 && !pending);
}
"""


class WindowHandoff(unittest.TestCase):
    def test_window_handoff(self):
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++")
        if not compiler:
            self.skipTest("C++ compiler required")
        with tempfile.TemporaryDirectory() as name:
            target = Path(name) / "handoff"
            subprocess.run([compiler, "-std=c++20", "-I", str(PLUGIN), "-x", "c++", "-",
                            "-o", str(target), "-UNDEBUG"], input=CASE, text=True, check=True,
                           timeout=45)
            subprocess.run([str(target)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()

