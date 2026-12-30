/* SPDX-License-Identifier: MIT */
/* What is particular to the KGSL rings. */
#include <condition_variable>
#include <mutex>
#include <thread>
#include "GpuRig.h"

/* KGSL kills a hung context and lets its timestamps jump. The job is not done. */
static void killed()
{
    Rig rig;
    Client a(rig);
    const auto q=a.queue();
    a.submit(q.handle,{{a.ib(1)}});
    rig.run();
    CHECK(a.slot(q.value_slot)==1);
    for(unsigned ring=0;ring<GpuRings::Count;++ring)CHECK(!rig.rings.broken(ring));
    rig.hang_at=2;
    a.submit(q.handle,{{a.ib(2)}});
    a.submit(q.handle,{{a.ib(3)}});
    rig.run();
    rig.kill();
    rig.interrupt();
    CHECK(a.slot(q.value_slot)==1 && rig.onRing());    /* nobody was told that they are */
    unsigned bad=0;
    for(unsigned ring=0;ring<GpuRings::Count;++ring)bad+=rig.rings.broken(ring);
    CHECK(bad==1);
    rig.hang_at=0;
    rig.recover(true);
    rig.run();
    CHECK(a.slot(q.fault_slot)>=2 && a.slot(q.value_slot)==3 && !rig.onRing());
    a.submit(q.handle,{{a.ib(4)}});
    rig.run();
    CHECK(rig.ran.back()==4);
    for(unsigned ring=0;ring<GpuRings::Count;++ring)CHECK(!rig.rings.broken(ring));
}

/* The GPU is with somebody else by the time the kill is noticed. He is not to blame. */
static void innocent()
{
    Rig rig;
    Client bad(rig,"bad"),good(rig,"good");
    const auto bq=bad.queue(),gq=good.queue();
    rig.hang_at=7;
    bad.submit(bq.handle,{{bad.ib(7)}});
    good.submit(gq.handle,{{good.ib(8)}});
    good.submit(gq.handle,{{good.ib(9)}});
    CHECK(!rig.step());
    rig.kill();
    CHECK(rig.step());                                 /* KGSL goes on: job 8 */
    rig.interrupt();
    CHECK(rig.rings.broken(rig.rings.current()) && good.slot(gq.value_slot)==1 && !bad.slot(bq.value_slot));
    rig.recover(true);
    rig.work();
    CHECK(bad.slot(bq.fault_slot)==1 && bad.slot(bq.value_slot)==1);
    CHECK(!good.slot(gq.fault_slot) && good.slot(gq.value_slot)==2 && rig.ran.back()==9);
}

/* A job that comes after the kill is refused by the kernel. */
static void refused()
{
    Rig rig;
    const GpuIb none[1]={};
    uint32_t seq=0;
    GpuRange r;GpuMemory m;
    CHECK(!m.allocate(Page,36,true) && !rig.space.reserve(&r,Page) && !rig.space.map(&r,m,{ArmSmmu4KRead,true}));
    *static_cast<uint32_t *>(m.mapping())=9;
    const GpuIb ib={r.iova,4,0};
    rig.hang_at=9;
    CHECK(!rig.rings.submit(1,0,&ib,1,&seq) && seq==1 && !rig.step());
    rig.kill();
    CHECK(!rig.rings.submit(1,0,&ib,1,&seq) && seq==2);
    CHECK(rig.shared()->failed[1]==-EDEADLK && rig.rings.broken(1) && !rig.rings.broken(0));
    CHECK(!rig.rings.submit(0,0,nullptr,0,&seq) && rig.step() && rig.rings.completed(0)==1);
    CHECK(!rig.rings.submit(2,0,none,1,&seq) && rig.shared()->failed[2]==-EINVAL);     /* an IB of nothing */
    rig.hang_at=0;
    rig.restart();
    CHECK(!rig.rings.broken(1) && !rig.rings.broken(2) && rig.rings.completed(1)==2 && !rig.rings.pending(1));
    CHECK(!rig.rings.submit(1,0,&ib,1,&seq) && seq==3 && rig.step() && rig.rings.completed(1)==3);
    rig.space.release(&r);m.release();
}

/* The host's thread is never blocked by a full context. */
static void depth()
{
    Rig rig;
    uint32_t seq=0;
    for(unsigned i=0;i<YgMaxDepth;++i)CHECK(!rig.rings.submit(1,0,nullptr,0,&seq));
    CHECK(rig.rings.submit(1,0,nullptr,0,&seq)==kIOReturnBusy && !rig.rings.submit(0,0,nullptr,0,&seq));
    CHECK(rig.step() && rig.rings.completed(0)==1 && !rig.rings.completed(1));     /* the desktop's first */
    CHECK(rig.step() && rig.rings.completed(1)==1 && !rig.rings.submit(1,0,nullptr,0,&seq) && seq==YgMaxDepth+1);
    while(rig.step()) {}
    CHECK(rig.rings.completed(1)==YgMaxDepth+1);
}

// A scheduler which cannot run the KGSL dispatcher while the guest spins.
// Wrap GpuSleepUs(unsigned) only in this test binary. The first sleep
// completes the cold job, the timestamp pair must be taken without sleep.
static thread_local Rig *blocked;
static thread_local unsigned yielded;
extern "C" void __real__Z10GpuSleepUsj(unsigned us);
extern "C" void __wrap__Z10GpuSleepUsj(unsigned us)
{
    if(!blocked) {__real__Z10GpuSleepUsj(us);return;}
    CHECK(us==1000 && blocked->rings.pending(0)==1);
    CHECK(blocked->step());
    if(++yielded==1)blocked->eager=true;
}

static void coldClock()
{
    Rig rig;
    blocked=&rig;
    yielded=0;
    uint64_t gpu=0,cpu=0;
    CHECK(!rig.rings.clocks(&gpu,&cpu));
    CHECK(yielded==1 && rig.rings.completed(0)==2 && gpu && cpu);
    CHECK(rig.counter(cpu)>=gpu && rig.counter(cpu)-gpu<20000);
    rig.eager=false;
    CHECK(!rig.rings.coherent());
    CHECK(yielded==4 && rig.rings.completed(0)==5 && !rig.rings.pending(0));
    blocked=nullptr;
    if(!failures)std::puts("COLD_CLOCK_OK warmup=1 sample=0 coherent=3 completed=5");
}

/* The counter and the clock at one instant, on a ring that goes on counting. */
static void clocks()
{
    Rig rig;
    uint64_t gpu=0,cpu=0;
    uint32_t seq=0;
    rig.eager=true;
    rig.cp_ahead=5000;
    CHECK(!rig.rings.clocks(&gpu,&cpu));
    CHECK(int64_t(gpu-rig.counter(cpu))<=0 && rig.counter(cpu)-gpu<20000);     /* a millisecond */
    const size_t ranges=rig.space.rangeCount(),objects=rig.objects();
    CHECK(!rig.rings.coherent());
    rig.stale=true;
    CHECK(rig.rings.coherent()==kIOReturnUnsupported);
    CHECK(rig.space.rangeCount()==ranges && rig.objects()==objects);
    CHECK(rig.faults.empty() && !rig.rings.pending(0) && !rig.rings.submit(0,0,nullptr,0,&seq) && seq==7 && !rig.rings.pending(0));
}

/* No two pages are neighbours, so one object takes several calls. */
static void fragments()
{
    Rig rig;
    const size_t before=rig.objects();
    GpuMemory m;
    GpuRange r;
    const uint64_t bytes=(3*YgMaxSpans+5)*uint64_t(Page);
    CHECK(!m.allocate(bytes,36,false) && m.spanCount()>YgMaxSpans && !rig.space.reserve(&r,bytes));
    CHECK(!rig.space.map(&r,m,{ArmSmmu4KRead,true}) && rig.objects()==before+4);
    for(size_t i=0;i<m.spanCount();++i) {
        const GpuSpan &s=m.spans()[i];
        for(uint64_t at=0;at<s.bytes;at+=Page)CHECK(rig.reach(r.iova+s.offset+at)==s.physical+at && !rig.reach(r.iova+s.offset+at,true));
    }
    rig.space.unmap(&r);
    CHECK(!rig.reach(r.iova) && !rig.reach(r.iova+bytes-Page) && rig.objects()==before);
    rig.space.release(&r);m.release();
}

/* What the driver must not offer, and what a KGSL that cannot snoop would do to every picture. */
static void refusals()
{
    {
        Rig rig;
        Client a(rig);
        const size_t ranges=rig.space.rangeCount();
        GpuBoCreated out{};
        CHECK(a.create(&out,{0,1<<20,GpuBoNew,GpuBoSparse})==kIOReturnUnsupported && rig.space.rangeCount()==ranges);
        GpuMemory m;
        GpuRange r,over;
        CHECK(!m.allocate(4*Page,36,true) && !rig.space.reserve(&r,4*Page) && !rig.space.map(&r,m,{ArmSmmu4KRead,true}));
        yg_record q{};
        const yg_span span={m.spans()[0].physical,Page};
        q.op=YgMap;q.iova=r.iova+Page;q.length=Page;q.count=1;
        CHECK(rig.port().call(q,&span,sizeof span)==kIOReturnIOError && rig.shared()->error==-EEXIST);
        q.op=YgUnmap;q.count=0;
        CHECK(rig.port().call(q,nullptr,0)==kIOReturnIOError && rig.reach(r.iova+Page));    /* a part of a map */
        rig.space.release(&r);m.release();
    }
    Rig::snooping=false;
    {
        Rig rig;
        GpuMemory m;
        GpuRange r;
        CHECK(!m.allocate(Page,36,true) && !rig.space.reserve(&r,Page));
        yg_record q{};
        const yg_span span={m.spans()[0].physical,Page};
        q.op=YgMap;q.iova=r.iova;q.length=Page;q.flags=YgCached;q.count=1;
        CHECK(rig.port().call(q,&span,sizeof span)==kIOReturnIOError && rig.shared()->error==-EOPNOTSUPP && !rig.reach(r.iova));
        CHECK(rig.space.map(&r,m,{ArmSmmu4KRead,true})==kIOReturnIOError && !rig.reach(r.iova));
        rig.space.release(&r);m.release();
    }
    Rig::snooping=true;
}

/* Records the guest should never write end the service, not the GPU driver. */
static void nonsense()
{
    const auto one=[](yg_record r,uint32_t claimed) {
        Rig rig;
        yg_shared *s=rig.shared();
        const int calls=rig.ioctls;
        r.bytes=claimed;
        std::memcpy(s->stream+s->head%YgStreamBytes,&r,sizeof r);
        s->head+=claimed<64?64:claimed;
        rig.ring_bell();
        const bool gone=s->lost,answered=s->error;
        CHECK(rig.ioctls==calls);
        s->lost=0;s->tail=s->head;s->sleeping=1;       /* so that the rig can end */
        CHECK(!rig.port().start(s,[](void *c) {static_cast<Rig *>(c)->ring_bell();},static_cast<Rig *>(&rig)));
        return gone?2:answered?1:0;
    };
    yg_record r{};
    r.op=YgMap;r.iova=Rig::Base;r.length=Page;r.count=YgMaxSpans+1;
    CHECK(one(r,64)==2);
    r.count=1;
    CHECK(one(r,64)==1);                               /* a span of no bytes */
    r.count=2;                                         /* one fits */
    CHECK(one(r,64)==2 && one(r,0)==2 && one(r,8)==2 && one(r,72)==2 && one(r,YgStreamBytes)==2);
    r.op=YgUnmap;r.count=0;r.iova=Rig::Base+(1<<20);
    CHECK(one(r,64)==0);
    r.iova=Rig::Base;CHECK(one(r,64)==1);              /* a part of something bigger */
    r.iova=0;CHECK(one(r,64)==1);
    r.iova=Rig::Base+Rig::Size-Page;r.length=2*Page;CHECK(one(r,64)==1);
    r.iova=Rig::Base+1;r.length=Page;CHECK(one(r,64)==1);
    r.iova=Rig::Base;r.length=~uint64_t(Page-1);CHECK(one(r,64)==1);
    r.op=99;CHECK(one(r,64)==1);
}

/* With the host on a thread of its own: no bell is missed, and the stream wraps often. */
static void bells()
{
    static yg_shared s;
    std::memset(static_cast<void *>(&s),0,sizeof s);
    struct Host {std::mutex m;std::condition_variable wake;bool rung=false,end=false;KgslPort port;uint64_t seen=0,naps=0;} host;
    const yg_ops ops={nullptr,[](void *,unsigned long request,void *arg) {
        if(request==IOCTL_KGSL_DRAWCTXT_CREATE)static_cast<kgsl_drawctxt_create *>(arg)->drawctxt_id=1;
        return 0;},[](void *,uint64_t,const yg_span *,uint32_t,uint64_t) {return 0;},[](void *,uint64_t,uint64_t) {},
        [](void *,uint32_t,uint32_t) {return 0;},[](void *) {}};
    static yg_host server;
    CHECK(!yg_open(&server,&ops,&s,uint64_t(1)<<30,uint64_t(1)<<30));
    std::thread thread([&] {
        for(;;) {
            while(yg_step(&server)>0) {++host.seen;host.port.answered();}
            if(!yg_idle(&server))continue;
            std::unique_lock held(host.m);
            if(!host.wake.wait_for(held,std::chrono::seconds(3),[&] {return host.rung || host.end;}))CHECK(!"a bell was missed");
            host.rung=false;++host.naps;
            yg_awake(&server);
            if(host.end)return;
        }
    });
    CHECK(!host.port.start(&s,[](void *c) {Host &h=*static_cast<Host *>(c);{std::lock_guard held(h.m);h.rung=true;}h.wake.notify_one();},&host));
    uint64_t sent=0;
    for(unsigned round=0;round<4000;++round) {
        yg_ib ibs[40];
        for(yg_ib &ib:ibs)ib={0x1000,1,0};
        for(unsigned i=0;i<round%7;++i) {
            yg_record r{};r.op=YgSubmit;r.count=40;
            while(host.port.post(r,ibs,sizeof ibs)==kIOReturnBusy)std::this_thread::yield();
            ++sent;
        }
        yg_record r{};r.op=YgUnmap;r.iova=s.base;r.length=Page;
        CHECK(!host.port.call(r,nullptr,0));++sent;
        if(round%50==0)std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    {std::lock_guard held(host.m);host.end=true;}
    host.wake.notify_one();
    thread.join();
    CHECK(host.seen==sent && s.head>10*uint64_t(YgStreamBytes) && host.naps>50);
    yg_shut(&server);
}

int main()
{
    killed();innocent();refused();depth();coldClock();clocks();fragments();refusals();nonsense();bells();
    HostShutdown();
    if(failures)std::printf("%d failed\n",failures);else std::puts("kgsl: ok");
    return failures!=0;
}
