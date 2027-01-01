/* SPDX-License-Identifier: MIT */
/* The accelerator that Metal finds in the hosted macOS: TurnipMetal's kernel core, with KGSL behind it. In the kernel collection it takes the
 * place of XnuCpuMetal and of XnuDrm. It and its user client have the names of Apple's, which sandbox profiles let programs open. */
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <kern/thread_call.h>
#include <linux64/linux64.h>
#include <mach/kmod.h>
#include "GpuUserClient.h"
#include "KgslRings.h"
#include "ScanoutProbe.h"

extern "C" void linux64_set_host_event_handler(void (*handler)(void *),void *argument);

/* IOGraphicsFamily's. kc-build fills the subclass's vtable from it. */
class IOAccelerator : public IOService {
    OSDeclareAbstractStructors(IOAccelerator)
};
class AGXAccelerator : public IOAccelerator {
    OSDeclareDefaultStructors(AGXAccelerator)
public:
    bool start(IOService *provider) override;
    IOReturn newUserClient(task_t,void *security,UInt32 type,OSDictionary *properties,IOUserClient **) override;
};
OSDefineMetaClassAndStructors(AGXAccelerator,IOAccelerator)

namespace {
enum : uint64_t {TickNs=1000000000,ReadyNs=100000000,DrainNs=200000000,ReadyTries=1200};
constexpr unsigned Cores=4;                            /* shader processors of the Adreno 730 */

struct Gpu {
    AGXAccelerator *service=nullptr;
    IOBufferMemoryDescriptor *region=nullptr;
    yg_shared *shared=nullptr;
    KgslPort port;
    GpuSpace space;
    KgslRings rings;
    GpuDevice device;
    GpuCall *work=nullptr,*tick=nullptr;
    unsigned tries=0;
    bool running=false,gone=false;
} gpu;

// Completed GPU jobs and display retirements use the hosted interrupt.
// Schedule a separate source on the display gate, never enter it inline.
IOLock *panelLock;
IOTimerEventSource *panelTimer;
unsigned *retirement;
unsigned retired, interested;
GpuMoment panelTarget{};

void panelProgress()
{
    auto *lock = __atomic_load_n(&panelLock, __ATOMIC_ACQUIRE);
    if (!lock) return;
    IOLockLock(lock);
    if (panelTimer) {
        unsigned seq = __atomic_load_n(retirement, __ATOMIC_ACQUIRE);
        bool reached=!panelTarget.timeline || panelTarget.timeline->reached()>=panelTarget.value;
        if ((reached && __atomic_exchange_n(&interested, 0, __ATOMIC_ACQ_REL)) || seq != retired) {
            retired = seq;
            panelTimer->setTimeoutUS(1);
        }
    }
    IOLockUnlock(lock);
}

unsigned long hosted(unsigned call,uint64_t argument,void *answer)
{
    return linux64_call2(static_cast<enum linux64_call>(call),argument,reinterpret_cast<unsigned long>(answer));
}
void bell(void *) {hosted(YgCallBell,0,nullptr);}

/* The host's interrupt: a job ended, a call was answered, or something is wrong. Nothing here waits. */
void event(void *)
{
    gpu.port.answered();
    if(!__atomic_load_n(&gpu.running,__ATOMIC_ACQUIRE))return;
    gpu.device.completed();
    GpuCallEnter(gpu.work);
}

bool anyBroken()
{
    for(unsigned ring=0;ring<GpuRings::Count;++ring)if(gpu.rings.broken(ring))return true;
    return false;
}
/* KGSL killed a context, or refused a job of it. The others' jobs that are on the GPU get a moment to end, for what is not done is done again. */
void recover()
{
    gpu.device.halt(true);
    for(const uint64_t end=GpuDeadlineAfterNs(DrainNs);GpuNow()<end;IOSleep(2)) {
        uint32_t left=0;
        for(unsigned ring=0;ring<GpuRings::Count;++ring)if(!gpu.rings.broken(ring))left+=gpu.rings.pending(ring);
        if(!left)break;
    }
    gpu.device.completed();
    gpu.rings.look();
    uint32_t again=0;
    gpu.device.rewind(true,&again);
    const IOReturn status=gpu.port.lost()?kIOReturnNotResponding:gpu.rings.restart();
    if(status) {
        IOLog("YudiGpu: no recovery, %#x\n",status);
        gpu.gone=true;
        gpu.device.lose();
        return;
    }
    IOLog("YudiGpu: recovered, %u jobs run again\n",again);
    gpu.device.halt(false);
}
/* On a thread, once more after every interrupt that came meanwhile, never beside itself. */
void work(void *,void *)
{
    if(gpu.gone)return;
    if(anyBroken())recover();
    if(!gpu.gone)gpu.device.retired();
    panelProgress();
}

IOReturn start()
{
    const yg_shared &s=*gpu.shared;
    IOReturn status=gpu.port.start(gpu.shared,bell,nullptr);
    if(!status)status=gpu.space.start(&gpu.port);
    if(!status)status=gpu.rings.start(&gpu.port,&gpu.space);
    if(status)return status;
    uint64_t ticks=0,now=0;
    const IOReturn clock=gpu.rings.clocks(&ticks,&now);    /* the first job there is */
    if(clock) {IOLog("YudiGpu: the first job did not end, %#x\n",clock);return clock;}

    /* Every buffer relies on it. Without, pictures would be wrong now and then, and nobody would know why. */
    if(const IOReturn sees=gpu.rings.coherent()) {IOLog("YudiGpu: the GPU does not see the CPU's caches, %#x\n",sees);return sees;}

    GpuDeviceConfig config{};
    config.rings=&gpu.rings;config.space=&gpu.space;config.output_bits=36;
    config.power={nullptr,[](void *) {return kIOReturnSuccess;},[](void *) {},[](void *) {return true;},[](void *) {},[](void *) {return false;},
        [](void *) {GpuCallEnter(gpu.work);},[](const char *line) {IOLog("YudiGpu: %s\n",line);}};
    GpuInfo &info=config.info;
    info.chip_id=s.chip_id;info.flags=GpuInfoCached;info.cores=Cores;
    info.gmem_base=s.gmem_base;info.gmem_bytes=s.gmem_bytes;info.uche_trap_base=s.uche_trap_base;
    /* As Turnip has it for KGSL, tu_knl_kgsl.cc. */
    info.highest_bank_bit=s.highest_bank_bit;info.ubwc_version=s.ubwc_version;
    info.ubwc_swizzle=s.ubwc_version==1?7:6;info.macrotile_mode=s.ubwc_version>=4;
    info.max_bo_bytes=GpuMemoryMaxBytes;
    info.budget_bytes=max_mem/3*2;
    config.render_reserve=max_mem/16;
    status=GpuStart(&gpu.device,gpu.service,config);
    if(status)return status;
    gpu.device.setClock(ticks,now);
    return kIOReturnSuccess;
}
/* Once a second; and until then, whether the service is there. It may come later than this. */
void tick(void *,void *)
{
    if(gpu.gone)return;
    if(!gpu.running) {
        if(__atomic_load_n(&gpu.shared->magic,__ATOMIC_ACQUIRE)!=YgMagic) {
            if(++gpu.tries==ReadyTries) {IOLog("YudiGpu: no yudi-gpu on the host\n");return;}
            GpuCallEnterDelayed(gpu.tick,GpuDeadlineAfterNs(ReadyNs));
            return;
        }
        if(const IOReturn status=start()) {IOLog("YudiGpu: %#x\n",status);gpu.gone=true;return;}
        __atomic_store_n(&gpu.running,true,__ATOMIC_RELEASE);
        IOLog("YudiGpu: Adreno %08x, %llu MiB for programs\n",gpu.shared->chip_id,gpu.device.lost()?0ull:max_mem/3*2>>20);
        gpu.service->registerService();
    }
    gpu.device.tick();
    if(gpu.port.lost() || anyBroken())GpuCallEnter(gpu.work);
    GpuCallEnterDelayed(gpu.tick,GpuDeadlineAfterNs(TickNs));
}
}

// Draws before the accelerator registers have no native writer.
extern "C" bool yudi_gpu_panel_listen(IOTimerEventSource *timer, unsigned *seq)
{
    auto *lock = __atomic_load_n(&panelLock, __ATOMIC_ACQUIRE);
    if (!lock) {
        if (!timer) return true;
        IOLock *created = IOLockAlloc();
        if (!created) return false;
        if (__atomic_compare_exchange_n(&panelLock, &lock, created, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE))
            lock = created;
        else
            IOLockFree(created);
    }
    IOLockLock(lock);
    if (panelTarget.timeline) panelTarget.timeline->release();
    panelTarget={};
    panelTimer = timer;
    retirement = seq;
    retired = seq ? __atomic_load_n(seq, __ATOMIC_ACQUIRE) : 0;
    __atomic_store_n(&interested, 0, __ATOMIC_RELEASE);
    IOLockUnlock(lock);
    return true;
}

extern "C" void yudi_gpu_panel_arm()
{
    __atomic_store_n(&interested, 1, __ATOMIC_RELEASE);
}

extern "C" bool yudi_gpu_panel_due()
{
    IOLockLock(panelLock);
    bool ready=!panelTarget.timeline || panelTarget.timeline->reached()>=panelTarget.value;
    IOLockUnlock(panelLock);
    return ready;
}

// Distinguish real GPU writeback from a KGSL timestamp jump after reset.
extern "C" bool yudi_gpu_panel_written(unsigned seq)
{
    return !seq || (!gpu.gone && !gpu.rings.broken(GpuRings::Desktop) &&
            int32_t(gpu.rings.completed(GpuRings::Desktop)-seq)>=0);
}

extern "C" void yudi_gpu_panel_ring(unsigned bits)
{
    hosted(852, bits, nullptr);
}

extern "C" void yudi_gpu_scanout_writer(const void *surface, YudiWriter *out)
{
    *out = __atomic_load_n(&gpu.running, __ATOMIC_ACQUIRE)
        ? YudiScanoutProbe::read(gpu.device, surface) : YudiWriter{};
}

extern "C" void *yudi_gpu_panel_pin(const void *surface, YudiWriter *out)
{
    void *pin = nullptr;
    GpuMoment next{};
    *out = __atomic_load_n(&gpu.running, __ATOMIC_ACQUIRE)
        ? YudiScanoutProbe::read(gpu.device, surface, &pin, gpu.shared->present, &next)
        : YudiWriter{};
    IOLockLock(panelLock);
    auto *last=panelTarget.timeline;
    panelTarget=next;
    IOLockUnlock(panelLock);
    if (last) last->release();
    return pin;
}

extern "C" void yudi_gpu_panel_unpin(void *pin)
{
    YudiScanoutProbe::unpin(gpu.device, pin);
}

bool AGXAccelerator::start(IOService *provider)
{
    if(!IOService::start(provider) || gpu.service || !linux64_hook)return false;
    const size_t bytes=round_page(sizeof(yg_shared));
    gpu.work=GpuCallAllocate(work,nullptr);
    gpu.tick=GpuCallAllocate(tick,nullptr);
    gpu.region=IOBufferMemoryDescriptor::inTaskWithPhysicalMask(kernel_task,static_cast<IOOptionBits>(kIODirectionInOut)|kIOMemoryPhysicallyContiguous|kIOMemoryMapperNone,
        bytes,((UINT64_C(1)<<36)-1)&~uint64_t(PAGE_SIZE-1));
    if(!gpu.work || !gpu.tick || !gpu.region || gpu.region->prepare())return false;
    gpu.shared=static_cast<yg_shared *>(gpu.region->getBytesNoCopy());
    bzero(gpu.shared,bytes);
    IOByteCount length=0;
    const uint64_t physical=gpu.region->getPhysicalSegment(0,&length,kIOMemoryMapperNone);
    if(!physical || length<bytes)return false;
    /* No "Removable" / "SafeEjectRequested": Metal skips a service that has either. */
    setProperty("MetalPluginName","TurnipMetal");
    setProperty("MetalPluginClassName","TurnipMetalDevice");
    setProperty("model","Adreno 730");
    gpu.service=this;
    linux64_set_host_event_handler(event,nullptr);
    int answer=-1;
    hosted(YgCallAttach,physical,&answer);
    if(answer) {
        IOLog("YudiGpu: the host has no GPU service, %d\n",answer);
        linux64_set_host_event_handler(nullptr,nullptr);
        return false;
    }
    hosted(YgCallBell,0,nullptr);
    GpuCallEnter(gpu.tick);
    return true;                                       /* registered once there is a GPU */
}
IOReturn AGXAccelerator::newUserClient(task_t task,void *security,UInt32 type,OSDictionary *properties,IOUserClient **handler)
{
    return GpuNewUserClient(this,task,security,type,properties,handler);
}

extern "C" {
kern_return_t native_kext_start(kmod_info_t *,void *) {return KERN_SUCCESS;}
kern_return_t native_kext_stop(kmod_info_t *,void *) {return KERN_FAILURE;}
}
