"""Exercise the fixed shared producer on a host with pre-mapped fake DMA slots."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

DRIVER = Path(__file__).resolve().parents[1] / 'source/xnulinux/kexts/XnuDisplay'

STUB = r"""
#include <cassert>
#include <cstdio>
#include <cstdarg>
#include <cstdint>
#include <cstring>
#include <random>
#include <vector>
#include "shared_scanout.h"
#include "ScanoutUpdate.h"
#include "../scanout-fingerprint.h"
#define YUDI_NATIVE_SCANOUT 1
#include "ScanoutWriter.h"
static YudiWriter writer{}, closing{};
static unsigned probes;
static bool transition;
extern "C" void yudi_gpu_scanout_writer(const void *surface, YudiWriter *out) {
    assert(surface);
    ++probes;
    *out=writer;
    if (transition) {
        writer=closing;
        transition=false;
    }
}
using IOSurface = unsigned;
static unsigned ioSurfaceUnlockSeed(const IOSurface *s) { return *s; }
static unsigned openWriters, injected, completed, severe, overlaps, moved, rejected;
static uint64_t ticks;
static unsigned temporary, comparisons, transientChecks;
static uint64_t mach_absolute_time() { return ++ticks; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *out) { *out=t; }
static unsigned ioSurfaceLockSeed(const IOSurface *s) { return *s + openWriters; }
static uint32_t ioSurfaceSurfaceID(IOSurface *) { return 17; }
static void IOLog(const char *fmt, ...) {
    char line[512];
    va_list args;
    va_start(args,fmt);
    vsnprintf(line,sizeof line,fmt,args);
    va_end(args);
    if (strstr(line,"YUDI_SCANOUT_BYTES ")) puts(line);
    if (strstr(line,"YUDI_SCANOUT_MOVED ")) {
        assert(strstr(line,"published=0"));
        assert(strstr(line,moved==1 ? "equal=1 " : "equal=0 "));
        ++moved;
        puts(line);
    }
    if (strstr(line,"YUDI_SCANOUT_COMPARE ")) {
        ++comparisons;
        assert(strstr(line,"published=0"));
        if (temporary) {
            unsigned src=0,dst=0,againSrc=0,againDst=0;
            const auto *pixel=strstr(line," found=1 x=1 y=0 channel=3 src=");
            assert(pixel && sscanf(strstr(pixel," src="),
                   " src=%x slot=%x checked=1 again=%x/%x",&src,&dst,&againSrc,&againDst)==4);
            assert(againSrc==againDst);
            assert((src^againSrc)==((temporary&1) ? 0x01000000u : 0u));
            assert((dst^againDst)==((temporary&2) ? 0x02000000u : 0u));
            ++transientChecks;
        }
        puts(line);
    }
    if (strstr(line,"YUDI_SCANOUT_REJECT ")) {
        assert(strstr(line,"published=0"));
        ++rejected;
        puts(line);
    }
    if (strstr(line,"YUDI_SCANOUT_OVERLAP ")) {
        assert(strstr(line,"published=0"));
        ++overlaps;
    }
    if (strstr(line,"YUDI_SCANOUT_READ ") && strstr(line," serial=0 ")) {
        ++severe;
        puts(line);
    }
}
struct IOMFBSwapIORequest { alignas(8) uint8_t data[3400]; };
constexpr auto kCurrentSwap=0, kSwapLayers=984, kSwapDropReasons=1004, kSwapMainSurface=2944;
constexpr unsigned kSwapLayerCount=4;
template<typename T> T &at(void *p, unsigned n) {return *reinterpret_cast<T *>(static_cast<uint8_t *>(p)+n);}
static uint8_t *srcPixels;
static void toggleDifference(uint8_t *dst) {
    if (temporary & 1) srcPixels[7]^=1;
    if (temporary & 2) dst[7]^=2;
}
static void inject(const IOSurface *s, uint8_t *dst, unsigned w, unsigned h, unsigned pitch) {
    unsigned pos = yudi_scanout_sample_coordinate(w,0)*4;
    unsigned y = yudi_scanout_sample_coordinate(h,0);
    switch(injected) {
        case 1: // A2 signature, RGB changes but unlock seed is still the same
            ++openWriters;
            srcPixels[y*pitch+pos]++;
            break;
        case 2: // complete writer during the copy
            ++*const_cast<IOSurface *>(s);
            srcPixels[y*pitch+pos]++;
            break;
        case 3: srcPixels[y*pitch+pos]++; break; // A2: slot saw previous version, stable counter
        case 4: dst[y*w*4+pos]++; break; // changed slot, stable source
        case 6: break; // A3 injection occurred before copying
        case 7: dst[3]++; break; // destination alpha outside all RGB probes
        case 8: srcPixels[7]++; break; // A4: unsampled source alpha, same seed
        case 11: srcPixels[h*w*4-4]++; break; // last visible pixel, B
        case 12: srcPixels[7]++; dst[3]++; break; // simultaneous corruption
        case 13: ++openWriters; dst[7]++; break; // corruption with writer active
        case 9: srcPixels[y*pitch+pos]++; dst[y*w*4+pos]+=2; break; // neither endpoint
        case 10: dst[h*w*4-1]++; break; // last visible byte

        case 5: ++openWriters; srcPixels[3]++; break; // missed by RGB sample
    }
    injected=0;
}
struct IOMemoryMap {
    alignas(64) uint8_t pixels[8*1024*1024];
    uint8_t *getVirtualAddress() { return pixels; }
};
static IOMemoryMap maps[YUDI_SCANOUT_SLOTS];
static unsigned cleans, barriers;
static bool rearm;
static yudi_scanout_control control;
struct XnuDisplay {
    IOMFBSwapIORequest *current;
    void swap_complete_gated() {assert(current); ++completed; current=nullptr;}
    void reportRetry(const char *);
    void retryShared_gated(bool);
    void submit(IOSurface *surface) {
        auto *swap=current;
        // SUBMIT
        swap_complete_gated();
    }
    bool copySurface(IOSurface *surface) {
        return copySharedBgra(srcPixels,fVideo.v_width*4,17,surface);
    }
    struct {uint64_t v_width, v_height;} fVideo;
    bool copySharedBgra(const uint8_t *, uint64_t, uint32_t, const IOSurface *);
    // FIELDS
};
"""

CASES = r"""
int main() {
    XnuDisplay display{};
    display.fFrameSeq=&control.frame_sequence;
    display.fFixedShared=true;
    display.fDisplaySerial=UINT32_MAX-1;
    control.enabled=1;
    control.abi=YUDI_SCANOUT_ABI;
    control.publication_generation=1;
    for (unsigned i=0; i<YUDI_SCANOUT_SLOTS; ++i) display.fSharedMaps[i]=maps+i;
    unsigned seed=0, serial=display.fDisplaySerial;
    auto &slot=control.slots[0];
    unsigned width=1280, height=800;
    auto push=[&](const std::vector<uint8_t> &src, unsigned stride, unsigned index) {
        display.fVideo={width,height};
        const auto bytes=width*height*4;
        control.group_count=(bytes+YUDI_SCANOUT_GROUP_BYTES-1)/YUDI_SCANOUT_GROUP_BYTES;
        auto &s=control.slots[index];
        const auto written=display.fSharedWritten;
        const auto reused=display.fSharedReused;
        cleans=0;
        assert(display.copySharedBgra(src.data(),stride,17,&seed));
        assert(s.state==YUDI_SLOT_READY && s.generation==control.publication_generation);
        assert(yudi_scanout_after(s.serial,serial));
        serial=s.serial;
        const auto *out=maps[index].pixels;
        for(unsigned y=0; y<height; ++y)
            assert(!memcmp(out+y*width*4,src.data()+y*stride,width*4));
        assert(s.fingerprint==yudi_scanout_fingerprint(out,bytes));
        const auto delta=display.fSharedWritten-written;
        assert(delta+display.fSharedReused-reused==bytes);
        assert((cleans==0)==(delta==0));
        return delta;
    };
    const unsigned full=width*height*4;
    std::vector<uint8_t> frame(full,77);
    assert(push(frame,width*4,0)==full && serial==UINT32_MAX);
    const unsigned original=slot.fingerprint;
    slot.state=YUDI_SLOT_READING;
    frame[2039]^=1; // unsampled alpha, unchanged seed and fingerprint
    assert(push(frame,width*4,1)==full && serial==1);
    assert(maps[0].pixels[2039]==77 && control.slots[1].fingerprint==original);
    control.slots[2].state=YUDI_SLOT_WRITING;
    assert(!display.copySharedBgra(frame.data(),width*4,17,&seed));
    assert(display.fDisplaySerial==serial && slot.state==YUDI_SLOT_READING);
    slot.state=YUDI_SLOT_FREE;
    const auto sparse=push(frame,width*4,0);
    assert(sparse==64 && cleans==1);
    slot.state=YUDI_SLOT_FREE;
    ++seed;
    assert(!push(frame,width*4,0) && serial==3);
    slot.state=YUDI_SLOT_FREE;
    ++control.publication_generation;
    assert(push(frame,width*4,0)==full);
    slot.state=YUDI_SLOT_FREE;
    frame[0]++;
    rearm=true; // disable/rearm during cleaning, don't publish stale READY
    assert(!display.copySharedBgra(frame.data(),width*4,17,&seed));
    assert(slot.state==YUDI_SLOT_FREE && display.fDisplaySerial==serial);
    assert(push(frame,width*4,0)==full);
    slot.state=YUDI_SLOT_FREE;
    control.enabled=0;
    assert(!display.copySharedBgra(frame.data(),width*4,17,&seed));
    control.enabled=1;
    control.publication_generation=0;
    slot.generation=0;
    assert(push(frame,width*4,0)==full);
    slot.state=YUDI_SLOT_FREE;
    ++control.publication_generation;
    // Only slot zero is writable. Exercise the actual gated retry and
    // publication code with no subsequent swaps to rescue a final update.
    IOMFBSwapIORequest swap{};
    at<uint8_t>(&swap,kSwapLayers)=1;
    at<IOSurface *>(&swap,kSwapMainSurface)=&seed;
    at<uint32_t>(&swap,980)=787;
    srcPixels=frame.data();
    seed=368;
    for (unsigned kind: {1u, 2u, 5u, 0u, 3u, 6u, 8u, 11u}) {
        display.current=&swap;
        const auto before=completed;
        const auto issued=display.fDisplaySerial;
        const auto published=display.fSharedFrames;
        injected=kind;
        if(!kind) ++openWriters;
        frame[10]++;
        display.submit(&seed);
        assert(!severe && completed==before && display.current==&swap && display.fRetry.swap==&swap);
        assert(slot.state==YUDI_SLOT_FREE && display.fDisplaySerial==issued && published==display.fSharedFrames);
        if(openWriters) {
            display.retryShared_gated(false);
            assert(slot.state==YUDI_SLOT_FREE && completed==before && display.fRetry.swap==&swap);
            ++seed;
            --openWriters;
        }
        cleans=0;
        display.retryShared_gated(false);
        if (kind==3 || kind==8 || kind==11) assert(cleans==1); // 64-byte change, not a forced full refresh
        if (kind==6) assert(cleans==0);  // already matches the new full image
        assert(!display.fRetry.swap && !display.current && completed==before+1);
        assert(slot.state==YUDI_SLOT_READY && slot.serial==issued+1 && published+1==display.fSharedFrames);
        assert(!memcmp(maps[0].pixels,frame.data(),full));
        slot.state=YUDI_SLOT_FREE;
    }
    assert(moved==4 && display.fRetry.recovered==8 && display.fRetry.abandoned==0 && display.fRetry.wasted>0);
    assert(overlaps==display.fRetry.conflicts && display.fRetry.retries==11);
    for(unsigned kind: {4u,7u,9u,10u,12u,13u}) {
        const auto hard=severe;
        display.current=&swap;
        const auto issued=display.fDisplaySerial;
        injected=kind;
        display.submit(&seed);
        assert(!display.current && !display.fRetry.swap && display.fDisplaySerial==issued);
        assert(slot.state==YUDI_SLOT_FREE && !display.fPublishedBytes[0] && severe==hard+1 && rejected==severe);
    }
    for (unsigned cancel=0; cancel<5; ++cancel) {
        display.current=&swap;
        openWriters=1;
        display.submit(&seed);
        assert(display.fRetry.swap==&swap);
        const auto before=completed;
        const auto issued=display.fDisplaySerial;
        if(cancel==0) ticks+=200000001;
        if(cancel==1) ++control.publication_generation;
        if(cancel==2) ++at<uint32_t>(&swap,980);
        if(cancel==3) at<IOSurface *>(&swap,kSwapMainSurface)=nullptr;
        display.retryShared_gated(cancel==4);
        at<IOSurface *>(&swap,kSwapMainSurface)=&seed;
        assert(completed==before+(cancel!=2) && !display.fRetry.swap && slot.state==YUDI_SLOT_FREE);
        assert(display.fDisplaySerial==issued && display.fRetry.abandoned==cancel+1);
        openWriters=0;
        ++seed;
    }
    assert(rejected==6 && severe==6 && comparisons==6);
    // At the original equality check only, alter the source, the slot or
    // both. By the diagnostic read they match the initial write again.
    // None of these transient mismatches may publish or schedule a retry.
    for (temporary=1; temporary<=3; ++temporary) {
        const auto issued=display.fDisplaySerial;
        const auto published=display.fSharedFrames;
        const auto attempts=display.fRetry.retries;
        const auto previous=completed;
        display.current=&swap;
        display.submit(&seed);
        assert(!display.current && !display.fRetry.swap && completed==previous+1);
        assert(display.fDisplaySerial==issued && display.fSharedFrames==published);
        assert(display.fRetry.retries==attempts && !display.fPublishedBytes[0]);
        assert(slot.state==YUDI_SLOT_FREE && severe==6+temporary && rejected==severe);
        assert(transientChecks==temporary && comparisons==severe);
    }
    temporary=0;
    // The invalidated slot must be usable again, with a fresh full copy.
    const auto issued=display.fDisplaySerial;
    const auto copied=display.fSharedWritten;
    display.current=&swap;
    display.submit(&seed);
    assert(!display.current && !display.fRetry.swap && slot.state==YUDI_SLOT_READY);
    assert(slot.serial==issued+1 && display.fSharedWritten==copied+full);
    assert(!memcmp(maps[0].pixels,frame.data(),full));
    slot.state=YUDI_SLOT_FREE;
    puts("PASS transient source, slot, simultaneous change and cold re-entry");
    // Change the source while a run is being cleaned. The original witness
    // and the stored slot must still agree, even when the next read sees
    // the new alpha. This also tests a cross-row, odd-pixel tail.
    for (unsigned pitch: {132u,144u}) {
        uint8_t input[144*3]={}, output[132*3]={};
        input[3]=37;
        ScanoutWitness first{};
        const auto n=updateScanoutBytes(output,input,132,pitch,3,true,first,
            [&](uint8_t *,uint64_t) { input[3]=87; });
        assert(n==(pitch==132 ? 64 : 396));
        const auto delta=scanoutMismatch(output,input,132,pitch,3);
        assert(delta.found && delta.x==0 && delta.y==0 && delta.channel==3);
        assert(delta.sourcePixel==87u<<24 && delta.slotPixel==37u<<24);
        assert(first.value()==delta.slot.value() && first.value()!=delta.source.value());
        input[3]=37;
        if (pitch>132) input[132]=131;
        auto closed=scanoutMismatch(output,input,132,pitch,3);
        assert(!closed.found && closed.source.value()==first.value() && closed.slot.value()==first.value());
        output[395]=5;
        auto last=scanoutMismatch(output,input,132,pitch,3);
        assert(last.found && last.x==32 && last.y==2 && last.channel==3);
        assert(last.source.value()==first.value() && last.slot.value()!=first.value());
    }
    uint8_t padded[12]={1,2,3,4,91,92,5,6,7,8,93,94};
    uint8_t compact[8]={1,2,3,4,5,6,7,8};
    ScanoutDifference compared{};
    assert(scanoutBytesEqual(compact,padded,4,6,2,compared) && !compared.found);
    padded[9]=1;
    assert(!scanoutBytesEqual(compact,padded,4,6,2,compared));
    assert(compared.found && compared.y==1 && compared.x==0 && compared.channel==3);
    // Cover each byte of the register groups and the 8/4-byte tail.
    for (unsigned row: {4u, 8u, 28u, 32u, 36u, 64u, 92u, 132u}) {
        for (unsigned pitch: {row, row+5}) {
            std::vector<uint8_t> input(pitch*3, 0xed), output(row*3, 0);
            for (unsigned y=0; y!=3; ++y) memset(input.data()+y*pitch,0,row);
            for (unsigned i=0; i<output.size(); ++i) {
                const auto where=(i/row)*pitch+i%row;
                input[where]=0x35;
                output[i]=0x62;
                assert(!scanoutBytesEqual(output.data(),input.data(),row,pitch,3,compared));
                assert(compared.found && compared.y==i/row && compared.x==(i%row)/4 && compared.channel==i%4);
                assert(compared.sourcePixel==(0x35u<<(8*(i%4))));
                assert(compared.slotPixel==(0x62u<<(8*(i%4))));
                output[i]=input[where]=0;
                // A new first difference elsewhere must not replace the probe.
                if (i>=4) output[0]=1;
                const auto again=scanoutMismatch(output.data(),input.data(),row,pitch,3,compared);
                assert(again.checked && again.checkedSource==0 && again.checkedSlot==0);
                assert(again.found==(i>=4));
                output[0]=0;
            }
            assert(scanoutBytesEqual(output.data(),input.data(),row,pitch,3,compared));
            assert(!compared.found);
        }
    }
    puts("PASS same-read first difference, row padding, odd last pixel and distinct later difference");
    puts("PASS A2/A3/A4 source races, eight recoveries, eleven retries, six hard rejects, first-load witness and padded alpha");
    serial=display.fDisplaySerial;
    puts("PASS open writer, mid-copy begin/end, unsampled mutation, final VBL retry, severe RGB and slot corruption, timeout, rearm, swap replacement, layer cancellation and shutdown");
    width=517; height=13;
    std::mt19937 random(3);
    for(unsigned i=0; i<800; ++i) {
        if (!(i%79)) { width=random()%1200+1; height=random()%128+1; }
        const auto stride=width*4+(i%13==5 ? 28 : 0);
        frame.resize(stride*height);
        if (i%9==0) for(auto &b:frame) b=random();
        else for(unsigned j=0; j<i%17; ++j) frame[random()%frame.size()]++;
        frame.back()++;
        if (i%3==0) seed++;
        const auto count=push(frame,stride,0);
        if (stride!=width*4) assert(count==width*4*height);
        slot.state=YUDI_SLOT_FREE;
    }
    printf("PASS serial-wrap, reader exclusion, cold slots, unchanged seed, hash collision, rearm, padded rows, 800 mutation frames, barriers=%u\n",barriers);
    printf("Synthetic single-pixel change: %u bytes, %llu written, %llu reused.\n",
           full,(unsigned long long)sparse,(unsigned long long)(full-sparse));
    // Exercise the real publication and retry code with unchanged CPU seeds.
    frame.assign(width*height*4,123);
    srcPixels=frame.data();
    const YudiWriter ready{10,7,7,YudiWriter::Tracked};
    const YudiWriter pending{10,7,6,YudiWriter::Tracked};
    const YudiWriter next{11,7,7,YudiWriter::Tracked};
    const YudiWriter busy{0,0,0,YudiWriter::Busy};
    const YudiWriter lost{0,0,0,YudiWriter::Lost};
    for (auto first: {pending,busy,lost,ready,YudiWriter{}}) {
        const auto before=completed, hard=severe, fences=barriers, calls=probes;
        const auto issued=display.fDisplaySerial;
        const auto frames=display.fSharedFrames;
        const auto priorBytes=display.fPublishedBytes[0];
        const auto priorSerial=slot.serial;
        writer=first;
        transition=!first.defer();
        closing=next;
        display.current=&swap;
        frame[0]++;
        display.submit(&seed);
        assert(display.current==&swap && display.fRetry.swap==&swap && slot.state==YUDI_SLOT_FREE);
        assert(completed==before && severe==hard && display.fDisplaySerial==issued);
        assert(display.fSharedFrames==frames && slot.serial==priorSerial);
        // Conflicts retain same-generation storage, never publish a new frame.
        assert(display.fPublishedBytes[0]==priorBytes);
        assert(probes==calls+(first.defer()?1:2) && barriers==fences+!first.defer());
        writer=next;
        display.retryShared_gated(false);
        assert(!display.current && !display.fRetry.swap && completed==before+1 && severe==hard);
        assert(slot.state==YUDI_SLOT_READY && slot.serial==issued+1 && display.fSharedFrames==frames+1);
        assert(!memcmp(maps[0].pixels,frame.data(),frame.size()));
        slot.state=YUDI_SLOT_FREE;
    }
    // Never hide even a transient compare fault behind a concurrent writer.
    const auto hard=severe;
    writer=ready;
    transition=true;
    closing=pending;
    temporary=2;
    display.current=&swap;
    display.submit(&seed);
    assert(!display.current && !display.fRetry.swap && slot.state==YUDI_SLOT_FREE);
    assert(severe==hard+1 && rejected==severe && !display.fPublishedBytes[0]);
    puts("PASS writer pending, busy, lost, changed before publish, retry and hard reject priority");
}
"""

class ScanoutDelta(unittest.TestCase):
    def test_published_pixels(self):
        cpp = (DRIVER / 'XnuDisplay.cpp').read_text()
        fields = cpp[cpp.index('    uint32_t *fFrameSeq;'):cpp.index('    uint8_t *fHalfToByte;')]
        fields += cpp[cpp.index('    uint32_t nextDisplaySerial()'):cpp.index('    }\n', cpp.index('    uint32_t nextDisplaySerial()')) + 6]
        retry = cpp[cpp.index('void XnuDisplay::reportRetry('):cpp.index('void XnuDisplay::program_hardware_gated()')]
        submit = cpp[cpp.index('            fRetry.overlap = false;',cpp.index('void XnuDisplay::program_hardware_gated()')):]
        submit = submit[:submit.index('        } else {')]
        method = cpp[cpp.index('bool XnuDisplay::copySharedBgra('):cpp.index('bool XnuDisplay::copySurface(')]
        # Pre-map every slot and emulate cache maintenance at a 64-byte granule.
        method = method[:method.index('        if (!fSharedMaps[i])')] + method[method.index('        unsigned free = '):]
        method = method.replace('const auto written = updateScanoutBytes(',
                                'if (injected==6) { srcPixels[yudi_scanout_sample_coordinate(height,0)*stride+yudi_scanout_sample_coordinate(width,0)*4]++; } '
                                'const auto written = updateScanoutBytes(')
        method = method.replace('asm volatile("mrs %0, ctr_el0" : "=r"(ctr));', 'ctr=4u<<16;')
        method = method.replace('asm volatile("dc cvac, %0" :: "r"(line) : "memory");', '++cleans;')
        method = method.replace('asm volatile("dsb sy" ::: "memory");',
                                '++barriers; inject(auditSurface,out,width,height,stride); if (rearm) { ++control->publication_generation; rearm=false; }')
        compare = 'const bool equal = scanoutBytesEqual(out, pixels, row, stride, height, firstDiff);'
        self.assertEqual(method.count(compare), 1)
        method = method.replace(compare, 'toggleDifference(out); '+compare+' toggleDifference(out);')
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'test.cpp'
            src.write_text(STUB.replace('// FIELDS', fields).replace('// SUBMIT',submit) + retry + method + CASES)
            exe = Path(d) / 'test'
            subprocess.run([os.environ.get('CXX','c++'),'-std=c++17','-O2','-Wall','-Werror',
                            '-I',DRIVER,src,'-o',exe],check=True)
            subprocess.run([exe],check=True,timeout=30)

# The same fixed desktop can instead expose pinned original pages. Exercise
# XnuDisplay's actual publication/retirement methods with deterministic memory
# descriptors. The matching scheduler exclusion runs in scanout-writer.cpp.
PANEL = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#include "shared_scanout.h"
#include "ScanoutWriter.h"
#include "../scanout-fingerprint.h"

constexpr unsigned kIOReturnSuccess=0, kIOMemoryMapperNone=0;
using IOByteCount=uint64_t;
static uint64_t now;
static uint64_t mach_absolute_time() {return ++now;}
static unsigned conflicts, samples;
static void IOLog(const char *message, ...) {
    if (strstr(message,"YUDI_PANEL_CONFLICT")) ++conflicts;
    if (strstr(message,"YUDI_SCANOUT_READ")) ++samples;
}
struct OSObject {
    int refs=1;
    void retain() {++refs;}
    void release() {assert(--refs>=1);}
};
struct IOSurface : OSObject {
    unsigned sid=1, seed=2, writing=0;
    int uses=0;
    bool pinned=false;
    YudiWriter writer{5,3,3,YudiWriter::Tracked};
};
static uint32_t ioSurfaceSurfaceID(IOSurface *s) {return s->sid;}
static uint32_t ioSurfaceUnlockSeed(IOSurface *s) {return s->seed;}
static uint32_t ioSurfaceLockSeed(IOSurface *s) {return s->seed+s->writing;}
static void ioSurfaceBeginUse(IOSurface *s) {assert(++s->uses==1);}
static void ioSurfaceEndUse(IOSurface *s) {assert(--s->uses==0);}
extern "C" void yudi_gpu_scanout_writer(const void *p, YudiWriter *writer) {
    *writer=static_cast<const IOSurface *>(p)->writer;
}
static unsigned panelArms, panelRings;
extern "C" bool yudi_gpu_panel_written(unsigned seq) {return !seq || seq==32;}
extern "C" void yudi_gpu_panel_arm() { ++panelArms; }
extern "C" void yudi_gpu_panel_ring(unsigned bits) { assert(bits==YUDI_PANEL_DESKTOP); ++panelRings; }
extern "C" void *yudi_gpu_panel_pin(const void *p, YudiWriter *w) {
    auto s=const_cast<IOSurface *>(static_cast<const IOSurface *>(p));
    *w=s->writer;
    if ((w->defer() && !w->producer) || w->state!=YudiWriter::Tracked || s->pinned) return nullptr;
    s->pinned=true;
    return s;
}
extern "C" void yudi_gpu_panel_unpin(void *pin) {
    auto s=static_cast<IOSurface *>(pin);
    assert(s->pinned);
    s->pinned=false;
}
struct IOMemoryDescriptor : OSObject {
    alignas(64) uint8_t data[1280*800*4]{};
    int prepared=0;
    bool fail=false, fault=false, missing=false, changed=false;
    unsigned prepare() {if (fail) return 1; assert(++prepared==1); return 0;}
    void complete() {assert(--prepared==0);}
    uint64_t getLength() {return sizeof(data);}
    uint64_t getPhysicalSegment(uint64_t off, IOByteCount *len, unsigned) {
        assert(prepared && off<getLength());
        *len=16384;
        return fault && off==16384 ? 1 : 0x900000000ULL+2*off;
    }
};
struct XnuDisplay {
    // DECLS
    uint32_t *fFrameSeq;
    uint32_t fDisplaySerial;
    uint64_t fSharedPixelCopies, fBootPixelCopies;
    struct {uint64_t v_width, v_height;} fVideo;
    struct {unsigned conflicts; bool overlap,swap;} fRetry;
    struct ScanoutReadSample {uint32_t sid,seed; uint64_t time;} fScanoutReadSamples[2];
    const uint8_t *surfaceBytes(IOSurface *s, IOMemoryDescriptor *m) {
        assert(s->uses && s->pinned && m->prepared);
        if (m->changed) ++s->seed;
        return m->missing ? nullptr : m->data;
    }
};
"""
PANEL_CASES = r"""
int main() {
    alignas(64) static struct { yudi_scanout_control c; yudi_panel_control panel; } page{};
    auto &c=page.c;
    auto &slot=c.slots[0];
    auto &panel=page.panel;
    static IOMemoryDescriptor a,b,d;
    IOSurface first,second,third;
    second.sid=2; third.sid=3;
    XnuDisplay display{};
    display.fVideo={1280,800};
    display.fFrameSeq=&c.frame_sequence;
    display.fDisplaySerial=UINT32_MAX-1;
    c.abi=YUDI_SCANOUT_ABI; c.group_count=250;
    auto publish=[&]{return display.publishPanel(&first,&a,0,5120);};
    auto rejected=[&]{
        assert(!publish() && slot.state==YUDI_SLOT_FREE && !first.pinned);
        assert(!a.prepared && a.refs==1 && !first.uses && first.refs==1);
    };
    rejected(); // No handshake.
    panel.enabled=YUDI_PANEL_ABI;
    c.enabled=1; rejected(); c.enabled=0;
    assert(!display.publishPanel(&first,&a,1,5120));
    assert(!display.publishPanel(&first,&a,0,5136));
    first.writing=1; rejected(); first.writing=0;
    first.writer.completed=2; rejected(); first.writer.completed=3;
    first.writer.state=YudiWriter::Unknown; rejected(); first.writer.state=YudiWriter::Tracked;
    a.fail=true; rejected(); a.fail=false;
    a.fault=true; rejected(); a.fault=false;
    a.missing=true; rejected(); a.missing=false;
    a.changed=true; rejected(); a.changed=false;
    assert(!samples && !display.fPanelPublished);

    a.data[0]=37;
    assert(publish() && first.pinned && first.uses && a.prepared);
    assert(samples==1 && a.refs==2 && first.refs==2);
    assert(slot.serial==UINT32_MAX && slot.state==YUDI_SLOT_READY);
    assert(slot.fingerprint==yudi_scanout_fingerprint(a.data,sizeof a.data));
    assert(panel.frames[0].surface_id==first.sid && panel.frames[0].seed==first.seed);
    for (unsigned j=0; j<250; ++j) assert(slot.groups[j]==0x900000000ULL+j*32768);
    assert(publish() && display.fPanelPublished==1 && samples==1);
    slot.state=YUDI_SLOT_READING;
    display.retirePanel(); assert(first.pinned && !conflicts);
    assert(display.publishPanel(&second,&b,0,5120));
    assert(c.slots[1].serial==1 && second.pinned && first.pinned);
    assert(!publish()); // The earlier frame is still reading.
    assert(display.publishPanel(&third,&d,0,5120));
    c.slots[1].state=YUDI_SLOT_READING;
    display.retirePanel(); assert(first.pinned && second.pinned && third.pinned);
    slot.state=YUDI_SLOT_FREE; slot.serial=2; // A stale retirement cannot free this pin.
    display.retirePanel(); assert(first.pinned);
    slot.serial=UINT32_MAX;
    display.retirePanel(); assert(!first.pinned && second.pinned && third.pinned);
    assert(a.prepared && a.refs==2 && !first.uses && first.refs==1);
    second.writing=1;
    display.retirePanel(); display.retirePanel();
    assert(conflicts==1 && second.pinned);
    c.slots[1].state=c.slots[2].state=YUDI_SLOT_FREE;
    display.retirePanel();
    assert(!second.pinned && !third.pinned && display.fPanelRetired==3);
    assert(b.prepared && d.prepared && second.refs==1 && third.refs==1);
    a.fault=true; // A rewalk would now fail.
    first.writer.producer=32; first.writer.completed=2;
    assert(publish() && display.fReused==1 && display.fAhead==1);
    assert(!slot.fingerprint && panel.producer[0]==32);
    display.releaseIdlePages();
    assert(a.prepared && !b.prepared && !d.prepared);
    slot.state=YUDI_SLOT_FREE; display.retirePanel(); display.releaseIdlePages();
    assert(!a.prepared && a.refs==1 && !first.uses && first.refs==1);
    a.fault=false; first.writer={7,3,3,YudiWriter::Tracked};
    assert(publish() && display.fRegistered==4 && panel.producer[0]==0);
    // wf0101a, recheck a pinned candidate without issuing a second swap.
    assert(slot.generation==YUDI_PANEL_CAN_SAMPLE);
    slot.state=YUDI_SLOT_READING;
    slot.generation=YUDI_PANEL_SAMPLE_REQUEST;
    const auto rings=panelRings,serial=slot.serial;
    const auto retired=display.fPanelRetired;
    first.writer.state=YudiWriter::Busy;
    display.retirePanel();
    assert(slot.generation==YUDI_PANEL_SAMPLE_REQUEST && panelRings==rings);
    first.writer.state=YudiWriter::Tracked;
    a.data[0]++;
    display.retirePanel();
    assert(slot.generation==YUDI_PANEL_SAMPLE_DONE && panelRings==rings+1);
    assert(slot.fingerprint==yudi_scanout_fingerprint(a.data,sizeof a.data));
    assert(first.pinned && a.prepared && first.uses==1 && first.refs==2);
    assert(display.fPanelRetired==retired && slot.state==YUDI_SLOT_READING && slot.serial==serial);
    display.retirePanel();
    assert(panelRings==rings+1);
    slot.generation=YUDI_PANEL_SAMPLE_REQUEST;
    first.writer.stamp++;
    display.retirePanel();
    assert(slot.generation==YUDI_PANEL_SAMPLE_FAILED && first.pinned);
    first.writer.stamp--;
    slot.generation=YUDI_PANEL_SAMPLE_REQUEST;
    first.writing=1;
    display.retirePanel();
    assert(slot.generation==YUDI_PANEL_SAMPLE_FAILED && first.pinned);
    first.writing=0;
    // The same sid is the first writer after wake. Neither power state
    // change permits it to write before a confirmed host retirement.
    slot.state=YUDI_SLOT_READING;
    display.panelPower(false);
    unsigned sleeping=slot.serial;
    assert(panel.sleep_after==sleeping && first.pinned);
    ++first.seed;
    assert(publish() && display.fDisplaySerial==sleeping);
    display.panelPower(true);
    assert(!publish() && first.pinned && panel.sleep_after==sleeping);
    slot.state=YUDI_SLOT_FREE;
    display.retirePanel();
    assert(!first.pinned && publish() && slot.serial==sleeping+1 && first.pinned);
    display.panelPower(false);
    slot.state=YUDI_SLOT_FREE;
    display.panelPower(true);
    assert(!first.pinned && a.prepared && publish());
    slot.state=YUDI_SLOT_FREE; display.retirePanel(); display.releaseIdlePages();
    assert(!display.fSharedPixelCopies && !display.fBootPixelCopies);
}
"""

class PanelScanout(unittest.TestCase):
    def test_lifetime(self):
        cpp = (DRIVER / 'XnuDisplay.cpp').read_text()
        decls = cpp[cpp.index('    struct PanelLease {'):cpp.index('    void publishCursor(')]
        start = cpp.index('    uint32_t nextDisplaySerial()')
        decls += cpp[start:cpp.index('    }\n', start) + 6]
        start = cpp.index('void XnuDisplay::panelPower(bool on)')
        methods = cpp[start:cpp.index('#endif', start)]
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / 'test.cpp'
            src.write_text(PANEL.replace('// DECLS', decls) + methods + PANEL_CASES)
            exe = Path(d) / 'test'
            subprocess.run([os.environ.get('CXX','c++'),'-std=c++17','-O2','-Wall','-Werror',
                            '-I',DRIVER,src,'-o',exe],check=True)
            subprocess.run([exe],check=True,timeout=30)
