// SPDX-License-Identifier: MIT
// Production queue/log/report owners and the controller's startup condition.
// Stand in for the IOKit factory, family and CoreCapture, never call a device.
#include "fixture.inc"

using Q=IO80211WorkQueue;
static bool missingLoop;
static unsigned calls, nulls;
static int parentCalls;
bool CCPipe::startPipe() {
    assert(!started && streams==1);
    started=true;
    ++calls;
    // CCLogPipe::start obtains the provider's workloop before adding a
    // source. Count a missing receiver instead of dereferencing it.
    if (!owner->getWorkLoop()) { ++nulls; return false; }
    return fault!=no_start;
}

struct YudiWifiAbi : IO80211Controller {
    YwQueueOwner work;
    YwReportOwner reporter;
    YwControllerLog logger;
    Q *attached=nullptr;
    IOService *provider=nullptr;
    IOService *station=nullptr;
    bool configured=true;
    unsigned identity=1;
    IOService *getProvider() const { return provider; }
#include "accessors.inc"
    CommonFaultReporter *getCommonFaultReporter() { return nullptr; }
    bool start(IOService *provider) override;
    Q *getWorkLoop() const override { return missingLoop ? nullptr : getWorkQueue(); }
    void teardown() {
        if (global && global==logger.get()) IO80211Controller::stop(provider);
        logger.close();
        reporter.close();
        work.close();
        if (attached) { attached->release(); attached=nullptr; }
    }
};

bool IO80211Controller::start(IOService *) {
    ++parentCalls;
    auto *self=static_cast<YudiWifiAbi *>(this);
    Q *loop=self->getWorkLoop();
    assert(loop && createWorkQueue() && loop==self->getWorkLoop());
    assert(!self->attached && !global);
    self->attached=loop;
    loop->retain();
    global=self->logger.get();
    return fault!=late_parent;
}
void IO80211Controller::stop(IOService *) {
    ++parentStops;
    assert(global);
}
using yw_radio=unsigned;
constexpr unsigned YW_READY=1;
static unsigned yw_bound_radio(unsigned *,yw_radio *) { return YW_READY; }
bool YudiWifiAbi::start(IOService *p) {
    auto *provider=p;
    yw_radio radio{};
#include "start.inc"
    return true;
}
int main(int argc,char **) {
    const bool before=argc==2;
    {
        IOService provider;
        auto test=[&](Fail why,bool unavailable,bool missing) {
            fault=why; Q::fail=unavailable; missingLoop=missing;
            calls=nulls=parentCalls=parentStops=stops=0;
            auto was=Q::created;
            YudiWifiAbi s;
            s.provider=&provider;
            bool started=s.start(&provider);
            if (before) {
                assert(!started && nulls==1 && calls==1 && !parentCalls && Q::created==was);
            } else {
                bool ok=!missing && !unavailable && why==pass;
                assert(started==ok && !nulls);
                assert(Q::created==was+(!unavailable));
                assert(calls==(!unavailable && !missing && why!=no_pipe));
                assert(parentCalls==(ok || why==late_parent));
                if (ok) {
                    assert(s.attached==s.work.get() && Q::alive==1 && s.attached->refs==2);
                    YudiWifiAbi other;
                    other.provider=&provider;
                    assert(!other.start(&provider) && calls==1 && Q::alive==1);
                    other.teardown();
                }
            }
            s.teardown(); s.teardown();
            assert(parentStops==parentCalls && !global && !s.attached);
            assert(!Q::current && !Q::alive && !allocations && !pipes && !streams && s.refs==1);
        };
        test(pass,false,false);
        if (!before) {
            test(pass,true,false);
            test(pass,false,true);
            test(no_pipe,false,false);
            test(no_start,false,false);
            test(late_parent,false,false);
            test(pass,false,false);
        }
    }
    assert(objects==1 && Q::created==Q::released);
    std::puts(before ? "before: real start condition reaches pipe with null workloop before family"
                     : "after: one queue reused; factory failure, missing loop, occupied, pipe, parent failure and retry handled");
}
