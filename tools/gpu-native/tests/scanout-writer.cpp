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
    const auto seen=read(1);
    CHECK(seen.state==YudiWriter::Tracked && seen.stamp && seen.target==next && seen.defer());
    CHECK(!read(2).defer());   // co-submitted read does not stall the display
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
}

int main()
{
    exercise();
    HostShutdown();
    if(failures) return 1;
    puts("SCANOUT_WRITER_OK pending -> completion, independent read, unrelated write, queue change");
}
