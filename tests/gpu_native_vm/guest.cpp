/* SPDX-License-Identifier: MIT */
/* Plays macOS: the kext's own classes, on memory and interrupts of xnu.c. */
#include <algorithm>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <csignal>
#include <fcntl.h>
#include <fstream>
#include <string>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <thread>
#include <unistd.h>
#include "GpuHost.h"
#include "HostSched.h"
#include "KgslRings.h"
#include "guest-ioctl.h"

static int failures,guest;
#define CHECK(x) do {if(!(x)) {std::printf("%d: %s\n",__LINE__,#x);++failures;}} while(0)
static uint8_t *memory;
static guest_info info;
constexpr uint64_t All=uint64_t(GUEST_RUNS)*GUEST_RUN_BYTES;

/* ---- the guest's page allocator, instead of IOKit's */
static std::vector<uint32_t> pool;                     /* free pages, in no order */
static uint64_t physical(uint64_t at) {return info.run[at/GUEST_RUN_BYTES]+at%GUEST_RUN_BYTES;}
static uint32_t *word(uint64_t pa)
{
    for(unsigned i=0;i<GUEST_RUNS;++i)if(pa-info.run[i]<GUEST_RUN_BYTES)return reinterpret_cast<uint32_t *>(memory+i*uint64_t(GUEST_RUN_BYTES)+pa-info.run[i]);
    std::abort();
}
static std::vector<std::pair<uint64_t,uint64_t>> small;    /* what has a mapping: neighbours */
IOReturn GpuMemory::allocate(size_t bytes,unsigned bits,bool contiguous)
{
    const size_t pages=bytes/GpuPageSize;
    spans_=static_cast<GpuSpan *>(std::malloc(pages*sizeof *spans_));
    if(contiguous || pages<=4) {
        static uint64_t next=All-(4<<20);              /* the last run is for these */
        CHECK(next+bytes<=All);
        mapping_=memory+next;spans_[0]={0,physical(next),bytes};span_count_=1;next+=bytes;
    } else for(size_t i=0;i<pages;++i) {
        CHECK(!pool.empty());
        spans_[span_count_++]={i*GpuPageSize,physical(pool.back()*uint64_t(GpuPageSize)),GpuPageSize};
        pool.pop_back();
    }
    bytes_=bytes;bits_=bits;wired_=true;
    return kIOReturnSuccess;
}
IOReturn GpuMemory::makeWriteCombined() {return kIOReturnSuccess;}
void GpuMemory::release()
{
    if(!mapping_)for(size_t i=0;i<span_count_;++i)
        for(unsigned r=0;r<GUEST_RUNS;++r)if(spans_[i].physical-info.run[r]<GUEST_RUN_BYTES)
            pool.push_back(uint32_t((r*uint64_t(GUEST_RUN_BYTES)+spans_[i].physical-info.run[r])/GpuPageSize));
    std::free(spans_);spans_=nullptr;span_count_=0;bytes_=0;wired_=false;mapping_=nullptr;
}

struct Service {
    pid_t pid;
    explicit Service(const char *path):pid(fork()) {if(!pid) {execl(path,path,nullptr);_exit(127);}}
    void end(int signal) {kill(pid,signal);int s=0;CHECK(waitpid(pid,&s,0)==pid);CHECK(signal==SIGKILL?WIFSIGNALED(s):WIFEXITED(s) && !WEXITSTATUS(s));}
};

struct Mac {
    yg_shared *shared;
    uint64_t pa;
    KgslPort port;
    GpuSpace space;
    KgslRings rings;
    std::atomic<bool> end{false};
    std::atomic<uint32_t> interrupts{0};
    std::thread irq;
    int ring_event=0;
    explicit Mac(uint64_t at,bool whole=true):shared(reinterpret_cast<yg_shared *>(memory+at)),pa(physical(at))
    {
        shared->magic=0;
        CHECK(!ioctl(guest,GUEST_ATTACH,&pa));
        ioctl(guest,GUEST_BELL);
        irq=std::thread([this] {
            uint32_t seen=0;
            while(!end) {
                const uint32_t before=seen;
                ioctl(guest,GUEST_IRQ,&seen);
                if(seen!=before) {++interrupts;port.answered();GpuWakeup(&ring_event);}
            }
        });
        for(int i=0;i<200 && __atomic_load_n(&shared->magic,__ATOMIC_ACQUIRE)!=YgMagic;++i)usleep(20000);
        CHECK(!port.start(shared,[](void *) {ioctl(guest,GUEST_BELL);},nullptr) && !space.start(&port) && (!whole || !rings.start(&port,&space)));
    }
    ~Mac() {end=true;irq.join();}
    void describe(const char *what,unsigned i)
    {
        std::printf("%s %u: lost %u error %d head %llu tail %llu done %llu sleeping %u interrupts %u faults %s\n",what,i,shared->lost,shared->error,
            (unsigned long long)shared->head,(unsigned long long)shared->tail,(unsigned long long)shared->done,shared->sleeping,interrupts.load(),"-");
        for(unsigned r=0;r<GpuRings::Count;++r)std::printf("  ring %u: failed %d retired %u completed %u pending %u broken %d\n",r,shared->failed[r],
            shared->retired[r],rings.completed(r),rings.pending(r),rings.broken(r));
    }
    bool wait(unsigned ring,uint32_t seq,uint64_t ms=20000)
    {
        const uint64_t deadline=GpuDeadlineAfterNs(ms*1000000);
        for(;;) {
            GpuAssertWait(&ring_event,deadline,false);
            if(int32_t(rings.completed(ring)-seq)>=0) {GpuClearWait();GpuBlock();return true;}
            if(rings.broken(ring)) {GpuClearWait();GpuBlock();return false;}
            if(GpuBlock()==GpuWaitTimedOut)return int32_t(rings.completed(ring)-seq)>=0;
        }
    }
};
struct Bo {
    Mac &m;GpuMemory memory;GpuRange range;
    Bo(Mac &mac,size_t bytes,bool writable=true,bool contiguous=false):m(mac)
    {
        CHECK(!memory.allocate(bytes,36,contiguous) && !m.space.reserve(&range,bytes));
        for(size_t i=0;i<bytes/4;++i)at(i)=0;
        CHECK(!m.space.map(&range,memory,{ArmSmmu4KRead|(writable?unsigned(ArmSmmu4KWrite):0u),true}));
    }
    ~Bo() {m.space.release(&range);memory.release();}
    uint32_t &at(size_t i) {const size_t b=i*4;for(size_t k=0;;++k) {const GpuSpan &s=memory.spans()[k];if(b-s.offset<s.bytes)return *word(s.physical+b-s.offset);}}
};
static void copy(Bo &ib,uint64_t from,uint64_t to,uint32_t words,uint32_t add,size_t at=0)
{
    const uint32_t w[]={0xc0de0001,uint32_t(from),uint32_t(from>>32),uint32_t(to),uint32_t(to>>32),words,add};
    for(size_t i=0;i<7;++i)ib.at(at+i)=w[i];
}
static uint64_t parameter(const char *name) {uint64_t v=~UINT64_C(0);std::ifstream("/sys/module/kgsl/parameters/"+std::string(name))>>v;return v;}
/* Pages of the guest that the service or KGSL refers to. */
static uint32_t loans() {guest_info i{};ioctl(guest,GUEST_INFO,&i);return i.lent;}
static uint32_t settled(uint32_t want) {for(int i=0;i<100 && loans()!=want;++i)usleep(20000);return loans();}

/* The GPU works on the very pages of the guest, wherever they are. */
static void data(Mac &m)
{
    const uint32_t before=loans();
    const uint64_t faults=parameter("faults");
    {
        constexpr uint32_t Words=(6<<20)/4;            /* 1536 single pages: two loans */
        Bo a(m,6<<20),b(m,6<<20),ib(m,16384);
        CHECK(loans()==before+2*1536+4);
        for(uint32_t i=0;i<Words;++i)a.at(i)=i*2654435761u;
        copy(ib,a.range.iova,b.range.iova,Words,3);
        const GpuIb job={ib.range.iova,7,0};
        uint32_t seq=0;
        CHECK(!m.rings.submit(1,0,&job,1,&seq) && m.wait(1,seq));
        uint32_t bad=0;
        for(uint32_t i=0;i<Words;++i)bad+=b.at(i)!=i*2654435761u+3;
        CHECK(!bad && parameter("faults")==faults);
        /* A read-only object stays as it was. */
        Bo c(m,65536,false);
        c.at(5)=77;
        copy(ib,a.range.iova,c.range.iova,16,0);
        CHECK(!m.rings.submit(1,0,&job,1,&seq) && m.wait(1,seq) && c.at(5)==77 && parameter("faults")==faults+16);
    }
    CHECK(settled(before)==before);                    /* every page came back */
}

/* What one thread waking another costs here. A job takes four of those: the
 * service, KGSL, the interrupt's thread and the one that waits. */
static double wakeup()
{
    int there[2],back[2];
    CHECK(!pipe(there) && !pipe(back));
    std::thread echo([&] {char c;while(read(there[0],&c,1)==1 && write(back[1],&c,1)==1) {}});
    std::vector<double> us;
    for(unsigned i=0;i<500;++i) {
        char c=0;
        const auto t=std::chrono::steady_clock::now();
        CHECK(write(there[1],&c,1)==1 && read(back[0],&c,1)==1);
        us.push_back(std::chrono::duration<double,std::micro>(std::chrono::steady_clock::now()-t).count()/2);
    }
    close(there[1]);echo.join();close(there[0]);close(back[0]);close(back[1]);
    std::sort(us.begin(),us.end());
    return us[250];
}

/* One after another, each waited for: how long the way there and back takes. */
static void latency(Mac &m)
{
    Bo n(m,16384),ib(m,16384);
    copy(ib,n.range.iova,n.range.iova,1,1);
    const GpuIb job={ib.range.iova,7,0};
    std::vector<double> us,part[6];
    const unsigned Rounds=400;
    for(unsigned i=0;i<Rounds;++i) {
        uint32_t seq=0;
        const auto t=std::chrono::steady_clock::now();
        if(m.rings.submit(i&1,0,&job,1,&seq) || !m.wait(i&1,seq,5000)) {m.describe("latency",i);++failures;return;}
        const auto done=std::chrono::steady_clock::now();
        us.push_back(std::chrono::duration<double,std::micro>(done-t).count());
        guest_info g{};
        ioctl(guest,GUEST_INFO,&g);
        const uint64_t at[]={uint64_t(t.time_since_epoch().count()),g.bell_ns,parameter("command_ns"),parameter("start_ns"),parameter("retire_ns"),
            g.poke_ns,uint64_t(done.time_since_epoch().count())};
        for(unsigned k=0;k<6;++k)part[k].push_back((double(at[k+1])-double(at[k]))/1000);
    }
    CHECK(n.at(0)==Rounds);
    std::sort(us.begin(),us.end());
    const char *const names[]={"bell","service submits","GPU starts","GPU runs","interrupt","waiter runs"};
    for(unsigned k=0;k<6;++k) {std::sort(part[k].begin(),part[k].end());std::printf("  %s %.0f us\n",names[k],part[k][Rounds/2]);}
    std::printf("round trip in this emulator: median %.0f us, p99 %.0f us, one wake-up %.0f us\n",us[Rounds/2],us[Rounds*99/100],wakeup());
}

/* Several threads, all rings, more than a context takes. */
static void crowd(Mac &m)
{
    Bo n(m,16384),ib(m,16384);
    for(uint32_t r=0;r<4;++r)copy(ib,n.range.iova+r*64,n.range.iova+r*64,1,1,r*16);
    std::vector<std::thread> threads;
    for(unsigned r=0;r<4;++r)threads.emplace_back([&,r] {
        const GpuIb job={ib.range.iova+r*64,7,0};
        uint32_t seq=0;
        for(unsigned i=0;i<1500;++i)for(IOReturn e;(e=m.rings.submit(r,0,&job,1,&seq));) {
            if(e!=kIOReturnBusy) {CHECK(!e);return;}
            CHECK(m.wait(r,seq-YgMaxDepth/2));
        }
        CHECK(m.wait(r,seq));
    });
    for(auto &t:threads)t.join();
    for(uint32_t r=0;r<4;++r)CHECK(n.at(r*16)==1500);
}

/* KGSL kills a context. Its ring says so, the others go on, and new ones work. */
static void killed(Mac &m)
{
    Bo ib(m,16384),n(m,16384);
    ib.at(0)=0xc0dedead;
    copy(ib,n.range.iova,n.range.iova,1,1,16);
    const GpuIb hang={ib.range.iova,1,0},good={ib.range.iova+64,7,0};
    uint32_t a=0,b=0;
    CHECK(!m.rings.submit(2,0,&hang,1,&a) && !m.rings.submit(3,0,&good,1,&b));
    CHECK(m.wait(3,b) && !m.wait(2,a) && m.rings.broken(2) && !m.rings.broken(3) && m.rings.completed(2)==a-1);
    m.rings.look();
    CHECK(m.rings.current()==2);
    m.rings.stop();
    CHECK(m.rings.submit(3,0,&good,1,&b)==kIOReturnNotReady && !m.rings.restart() && !m.rings.broken(2));
    CHECK(!m.rings.submit(2,0,&good,1,&a) && m.wait(2,a) && n.at(0)==2);
}

int main(int argc,char **argv)
{
    std::setvbuf(stdout,nullptr,_IONBF,0);
    if(argc<2)return 2;
    guest=open("/dev/guest",O_RDWR);
    memory=static_cast<uint8_t *>(mmap(nullptr,All,PROT_READ|PROT_WRITE,MAP_SHARED,guest,0));
    if(memory==MAP_FAILED || ioctl(guest,GUEST_INFO,&info)) {std::perror("guest");return 2;}
    constexpr uint64_t Region=1<<20;
    for(uint32_t p=Region/GpuPageSize;p<(All-(4<<20))/GpuPageSize;++p)pool.push_back(p);
    for(size_t i=pool.size();i>1;--i)std::swap(pool[i-1],pool[(i*2654435761u)%i]);
    if(argc>2) {                                       /* without snooping the service gives the GPU nothing */
        Service service(argv[1]);
        Mac m(0,false);
        CHECK(m.rings.start(&m.port,&m.space)==0);
        GpuMemory memory;
        GpuRange range;
        CHECK(!memory.allocate(65536,36,false) && !m.space.reserve(&range,65536));
        CHECK(m.space.map(&range,memory,{ArmSmmu4KRead,true})==kIOReturnIOError);
        yg_record r{};
        const yg_span one={memory.spans()[0].physical,4096};
        r.op=YgMap;r.iova=range.iova;r.length=4096;r.flags=YgCached;r.count=1;
        CHECK(m.port.call(r,&one,sizeof one)==kIOReturnIOError && m.shared->error==-EOPNOTSUPP);
        m.space.release(&range);memory.release();
        m.rings.close();
        CHECK(!settled(0));
        service.end(SIGTERM);
        HostShutdown();
        close(guest);
        std::puts(failures?"blind: failed":"blind: ok");
        return failures!=0;
    }
    uint64_t wrong=0x1000;
    CHECK(ioctl(guest,GUEST_ATTACH,&wrong)<0 && errno==EINVAL);
    {
        Service service(argv[1]);
        Mac m(0);
        std::printf("space %llu GiB, chip %08x\n",(unsigned long long)(m.shared->size>>30),m.shared->chip_id);
        CHECK(m.shared->chip_id==0x07030002);
        data(m);std::puts("data");
        latency(m);
        crowd(m);std::puts("crowd");
        killed(m);std::puts("killed");
        /* Memory that is not the guest's is never lent. */
        yg_record r{};
        const yg_span outside={0x1000,4096};
        r.op=YgMap;r.iova=m.shared->base+(uint64_t(1)<<30);r.length=4096;r.count=1;
        CHECK(m.port.call(r,&outside,sizeof outside)==kIOReturnIOError && m.shared->error==-EINVAL && !m.port.lost());
        /* The service dies in the middle of work: macOS hears of it at once. */
        Bo n(m,1<<20);
        const uint32_t before=m.interrupts;
        service.end(SIGKILL);
        for(int i=0;i<500 && !(m.port.lost() && m.interrupts>before);++i)usleep(10000);
        uint32_t seq=0;
        CHECK(m.port.lost() && m.interrupts>before && m.rings.submit(1,0,nullptr,0,&seq)==kIOReturnNotResponding);
        CHECK(!settled(0));                          /* KGSL gave everything back */
    }
    std::puts("died");
    {
        Service service(argv[1]);                      /* and a new one starts over */
        {
            Mac m(0);
            data(m);
            m.rings.close();
            service.end(SIGTERM);
        }
        CHECK(!settled(0));
    }
    std::puts("again");
    {
        Service service(argv[1]);                      /* macOS halts first: the service lets go and ends */
        Mac m(0);
        Bo n(m,1<<20);
        const auto t=std::chrono::steady_clock::now();
        CHECK(!ioctl(guest,GUEST_END) && !settled(0) && m.port.lost());
        CHECK(std::chrono::steady_clock::now()-t<std::chrono::seconds(5));
        int s=0;
        CHECK(waitpid(service.pid,&s,0)==service.pid && WIFEXITED(s) && WEXITSTATUS(s)==1);
        CHECK(open("/dev/yudi-gpu",O_RDWR)<0 && errno==ENODEV && !ioctl(guest,GUEST_START));
    }
    std::puts("halted");
    HostShutdown();
    close(guest);
    if(failures)std::printf("%d failed\n",failures);else std::puts("guest: ok");
    return failures!=0;
}
