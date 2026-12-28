// SPDX-License-Identifier: MIT
// Portable replay of the actual 26B123 reporter owner, with an instrumented
// OSObject. The arm64e ABI is checked separately on the linked fileset.
#include <cassert>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cstdarg>
#include <new>

using IOReturn = int;
constexpr int kIOReturnSuccess=0, kIOReturnUnsupported=-1;
#define OSDeclareAbstractStructors(C)
#define OSDeclareDefaultStructors(C)
#define OSDefineMetaClassAndStructors(C,S)
static char recorded[128];
static void IOLog(const char *fmt,...) {
    va_list v;
    va_start(v,fmt);
    int n = vsnprintf(recorded,sizeof(recorded),fmt,v);
    va_end(v);
    assert(n>0 && static_cast<unsigned>(n)<sizeof(recorded));
}
static unsigned live, total;
static bool alloc_ok=true, init_ok=true;
struct OSObject {
    unsigned refs = 1;
    OSObject() { ++live; ++total; }
    virtual ~OSObject() { --live; }
    void retain() { ++refs; }
    void release() { assert(refs); if (!--refs) delete this; }
    static void *operator new(size_t n) noexcept { return alloc_ok ? malloc(n) : nullptr; }
    static void operator delete(void *p) { free(p); }
protected:
    virtual bool init() { return init_ok; }
};
#include "reporter/reporter.inc"

int main() {
    YwReportOwner report;
    unsigned starts=0, reads=0, stops=0;
    CommonFaultReporter *base=nullptr;
    auto attach=[&] {
        ++starts;
        base=report.forDriver();
        assert(base && base->refs==1);
        base->retain();
        return true;
    };
    auto get=[&] { ++reads; return base; };
    auto stop=[&] {
        ++stops;
        assert(base && base==report.forDriver() && base->refs==2);
        base->release();
        base=nullptr;
    };
    alloc_ok=false;
    assert(!report.start(attach,get,stop));
    alloc_ok=true;
    init_ok=false;
    assert(!report.start(attach,get,stop));
    init_ok=true;
    assert(!live && !starts && !reads && !stops);
    assert(!report.start([] {return false;},get,stop));
    assert(!live && !reads && !stops);
    assert(!report.start([&]{attach();return false;},get,stop));
    assert(!live && reads==1 && stops==1);
    assert(!report.start([&]{attach();stop();return false;},get,stop));
    assert(!live && reads==2 && stops==2);
    assert(report.start(attach,get,stop));
    assert(!report.start(attach,get,stop));
    assert(base->triggerFault(42,"unused",71,"unused",-3,"unused")==kIOReturnSuccess);
    assert(strcmp(recorded,"YudiWifi: fault code=42 line=71 detail=-3\n")==0);
    assert(base->registerCallbacks(nullptr,0,nullptr,nullptr)==kIOReturnUnsupported);
    assert(base->unregisterCallbacks(nullptr)==kIOReturnUnsupported);
    stop();
    assert(live==1 && reads==2 && stops==3 && starts==3);
    report.close();
    report.close();
    assert(!live && total==5);
    puts("PASS 5 reporter allocations, 0 live; failed allocation/init, early failure,"
         " partial attachment, already stopped, normal stop, double close,"
         " numeric-only logging, unsupported callbacks");
}
