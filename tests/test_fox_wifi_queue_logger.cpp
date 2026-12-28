// SPDX-License-Identifier: MIT
// No CoreCapture, IORegistry or radio I/O. Exercise the production owners
// and start ordering against retained factories and a borrowed global.
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>

using IOReturn=int;
constexpr int kIOReturnSuccess=0,kIOReturnUnsupported=-1;
#define OSDeclareAbstractStructors(C)
#define OSDeclareDefaultStructors(C)
#define OSDefineMetaClassAndStructors(C,S)
#define YW_LOG_REPLAY
enum Fail { pass, foreign, memory, no_pipe, no_stream, no_start, stolen, no_reporter,
            early_parent, monitor_failed, late_parent, replaced };
static Fail fault;
static int objects, allocations, pipes, streams, stops, parentStops;
static void IOLog(const char *,...) {}
static void *IOMallocZero(size_t n) {
    if (fault==memory) return nullptr;
    ++allocations; return calloc(1,n);
}
static void IOFree(void *p,size_t) {
    assert(p && allocations); --allocations; free(p);
}
struct OSObject {
    unsigned refs=1;
    OSObject() { ++objects; }
    virtual ~OSObject() { --objects; }
    void retain() { ++refs; }
    void release() { assert(refs); if (!--refs) delete this; }
protected:
    bool init() { return fault!=no_reporter; }
};
struct IOService : OSObject {};
struct CCPipeOptions;
struct CCStreamOptions;
struct CCPipe : IOService {
    IOService *owner=nullptr;
    bool started=false;
    static CCPipe *withOwnerNameCapacity(IOService *,const char *,const char *,const CCPipeOptions *);
    bool startPipe();
    void stopPipe() { assert(started); started=false; ++stops; }
    ~CCPipe() override { assert(!started && owner); owner->release(); --pipes; }
};
struct CCLogStream : IOService {
    CCPipe *pipe=nullptr;
    static CCLogStream *withPipeAndName(CCPipe *,const char *,const CCStreamOptions *);
    ~CCLogStream() override {
        if (pipe) { assert(!pipe->started); pipe->release(); --streams; }
    }
};
static CCLogStream other;
static CCLogStream *global;
struct IO80211Controller {
    static CCLogStream *getGlobalLogger() { return global; }
    static IOReturn setGlobalLogger(CCLogStream *s) {
        assert(!s && global && global!=&other);
        global=s;
        return 0;
    }
};
#include "reporter/reporter.inc"
#include "logger/capture.inc"

CCPipe *CCPipe::withOwnerNameCapacity(IOService *owner,const char *id,const char *name,
                                      const CCPipeOptions *o) {
    assert(owner && !strcmp(id,"org.xnulinux.driver.XnuEthernet") && !strcmp(name,"YudiRadio"));
    const unsigned words[]={0,0,1,0,0x20000,0,0x10000,0,1000};
    assert(!memcmp(words,o->word,sizeof(words)) && o->capacity==4194304 && o->mode==2);
    assert(!strcmp(o->title,name) && !strcmp(o->label,name) && !strcmp(o->group,"WiFi"));
    if (fault==no_pipe) return nullptr;
    auto *p=new CCPipe;
    p->owner=owner;owner->retain(); ++pipes;
    return p;
}
CCLogStream *CCLogStream::withPipeAndName(CCPipe *p,const char *n,const CCStreamOptions *o) {
    assert(p && !strcmp(n,"YudiRadio") && !strcmp(n,o->label) && !o->type);
    assert(o->levels[0]==~0u && o->levels[1]==~0u);
    if (fault==no_stream) return nullptr;
    auto *s=new CCLogStream;
    s->pipe=p;p->retain();++streams;
    return s;
}
bool CCPipe::startPipe() {
    assert(!started && streams==1);
    started=true;
    if (fault==stolen) global=&other;
    return fault!=no_start;
}

static void simulate(Fail fail) {
    fault=fail; stops=parentStops=0;
    global=fail==foreign ? &other : nullptr;
    IOService controller;
    YwControllerLog logger;
    YwReportOwner reports;
    CommonFaultReporter *attached=nullptr;
    bool entered=false;
    auto end=[&] {
        assert(!parentStops && logger.get() && global==logger.get());
        if (attached) { attached->release(); attached=nullptr; }
        ++parentStops;
    };
    auto parent=[&] {
        assert(!global && logger.get() && !allocations);
        entered=true;
        if (fail==early_parent) return false;
        global=logger.get();  // family publishes before monitor initialization
        if (fail==monitor_failed) return false;
        attached=reports.forDriver(); assert(attached); attached->retain();
        return fail!=late_parent;
    };
    auto start=[&](auto unwind) {
        return reports.start(parent,[&]{ return attached; },unwind);
    };
    bool ok=logger.start(&controller,start,end);
    assert(entered==(fail==pass || fail>=early_parent));
    assert(ok==(fail==pass || fail==replaced));
    if (ok) {
        assert(!logger.start(&controller,start,end));
        end();
        if (fail==replaced) global=&other;
    }
    logger.close(); logger.close(); reports.close();
    assert(!logger.get() && !attached && !allocations && !pipes && !streams);
    assert(objects==2 && controller.refs==1);
    assert(parentStops==(fail==pass || fail>=monitor_failed));
    assert(stops==(fail==pass || fail>=no_start));
    assert(global==((fail==foreign || fail==stolen || fail==replaced)?&other:nullptr));
    global=nullptr;
}
int main() {
    for (int i=pass;i<=replaced;i++) simulate(static_cast<Fail>(i));
    assert(objects==1);
    puts("PASS 12 logger paths, 0 retained pipes/streams; foreign before/during/after,"
         " options, factory failures, monitor and reporter failures, parent stop exactly once");
}
