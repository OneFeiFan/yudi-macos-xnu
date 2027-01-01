// SPDX-License-Identifier: MIT
// Actual GpuDevice and KGSL scheduling with deterministic steps, no hardware.
#include "GpuRig.h"
#include "ScanoutProbe.h"
#include <cstdio>

static void exercise()
{
    Rig rig;
    Client server(rig, "server", true);
    Rig::surface(1, Page, {&server.task});
    Rig::surface(2, Page, {&server.task});
    const auto a=server.import(1), b=server.import(2);
    const auto q=server.queue(), other=server.queue();
    auto read=[&](unsigned id) {
        return YudiScanoutProbe::read(rig.device, Rig::surfaces()[id].get());
    };
    CHECK(read(1).state==YudiWriter::Unknown && !read(1).defer());
    const auto next=server.submit(q.handle,{{server.ib(42)},{{a.handle,GpuSurfaceWrite,0},{b.handle,GpuSurfaceRead,0}}});
    rig.settle();
    void *pin=nullptr;
    auto acquire=[&](unsigned id, void **token) {
        return YudiScanoutProbe::read(rig.device, Rig::surfaces()[id].get(), token);
    };
    const auto seen=acquire(1,&pin);
    CHECK(!pin);
    CHECK(!acquire(2,&pin).defer() && !pin); // No tracked writer.
    CHECK(seen.state==YudiWriter::Tracked && seen.stamp && seen.target==next && seen.defer());
    CHECK(!read(2).defer());   // co-submitted read does not stall the display
    uint32_t accepted[64]={};
    const auto surface=Rig::surfaces()[1].get();
    GpuMoment want{};
    YudiScanoutProbe::read(rig.device,surface,&pin,accepted,&want);
    CHECK(!pin && want.timeline && want.value==next);
    want.timeline->release();
    for(unsigned i=0;i<64;i++) accepted[i]=i+64;
    YudiScanoutProbe::read(rig.device,surface,&pin,accepted);
    CHECK(!pin);   // an alias at the same modulo-64 position is stale
    for(unsigned i=0;i<64;i++) accepted[i]=i;
    const auto early=YudiScanoutProbe::read(rig.device,surface,&pin,accepted);
    CHECK(pin && early.producer && early.defer());
    YudiScanoutProbe::unpin(rig.device,pin);pin=nullptr;
    GpuRun run{};
    CHECK(rig.device.waitSurface(Rig::surfaces()[1].get(),GpuNow(),&run)==kIOReturnTimeout);
    CHECK(rig.step());
    CHECK(read(1).defer());    // submitted work is not a CPU completion
    rig.interrupt();
    const auto finished=read(1);
    CHECK(!finished.defer() && finished.completed==next && seen.stamp==finished.stamp);
    CHECK(!rig.device.waitSurface(Rig::surfaces()[1].get(),GpuNow(),&run));
    // A writer which began and finished between samples, same queue-local value.
    CHECK(server.submit(other.handle,{{server.ib(43)},{{a.handle,GpuSurfaceWrite,0}}})==next);
    rig.run();
    const auto replaced=read(1);
    CHECK(!replaced.defer() && replaced.target==finished.target && finished.changed(replaced));
    server.submit(q.handle,{{server.ib(44)},{{b.handle,GpuSurfaceWrite,0}}});
    rig.settle();
    CHECK(read(2).defer() && !replaced.changed(read(1)));
    rig.run();
    CHECK(!read(2).defer());

    // Simulate a KMS flip that keeps a previous frame on the panel. On
    // this queue the next write cannot start. Elsewhere reads and unrelated
    // frames still reach the rings, including a second concurrent lease.
    const auto active=acquire(1,&pin);
    CHECK(pin && !active.defer());
    void *second=nullptr;
    acquire(1,&second);
    CHECK(!second);
    server.submit(other.handle,{{server.ib(45)},{{a.handle,GpuSurfaceRead,0}}});
    rig.run();
    server.submit(q.handle,{{server.ib(46)},{{a.handle,GpuSurfaceWrite,0}}});
    server.submit(other.handle,{{server.ib(47)},{{b.handle,GpuSurfaceWrite,0}}});
    rig.run();
    CHECK(read(1).defer() && !read(2).defer());
    acquire(2,&second);
    CHECK(second);
    // Closing the first lease wakes the blocked job without requiring any
    // new submission or unrelated interrupt. The second stays on screen.
    YudiScanoutProbe::unpin(rig.device,pin);
    rig.run();
    CHECK(!read(1).defer() && active.changed(read(1)));
    YudiScanoutProbe::unpin(rig.device,second);
}

int main()
{
    exercise();
    HostShutdown();
    if(failures) return 1;
    puts("SCANOUT_WRITER_OK pending -> completion, independent read, unrelated write, queue change, panel exclusion and wake");
}
