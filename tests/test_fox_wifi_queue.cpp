// SPDX-License-Identifier: MIT
// Reuse the actual owner. Model just the verified queue factory, default
// slot, and separate IONetworkController reference, never a real kernel.
#include <cassert>
#include <cstdio>

struct IO80211WorkQueue {
    unsigned refs=1;
    static inline IO80211WorkQueue *current;
    static inline unsigned alive,created,released;
    static inline bool fail;
    static IO80211WorkQueue *workQueue() {
        if (fail) return nullptr;
        auto *q=new IO80211WorkQueue;
        ++alive; ++created;
        if (!current) current=q;
        return q;
    }
    static IO80211WorkQueue *getDefaultWorkQueue() {return current;}
    static void setDefaultWorkQueue(IO80211WorkQueue *p) {current=p;}
    void retain() {assert(refs);++refs;}
    void release() {
        assert(refs);
        if (!--refs) {
            assert(current!=this);
            --alive; ++released; delete this;
        }
    }
};
#include "owner.inc"

int main()
{
    using Q=IO80211WorkQueue;
    YwQueueOwner first,second;
    assert(!first.get());
    Q::fail=true;
    assert(!first.create() && !first.get());
    first.close();
    Q::fail=false;
    assert(first.create() && first.create());
    auto *base=first.get();
    assert(Q::created==1 && base==Q::current && base->refs==1);
    assert(!second.create() && !second.get());
    base->retain(); // IONetworkController::start after createWorkLoop
    assert(base->refs==2);
    first.close(); first.close(); // final free, also reached after failed start
    assert(!first.get() && !Q::current && base->refs==1 && Q::alive==1);
    base->release();
    assert(!Q::alive);
    // A foreign default before allocation belongs to the other provider.
    auto *foreign=Q::workQueue();
    assert(second.create() && second.get()!=foreign && Q::current==foreign);
    second.close();
    assert(Q::current==foreign && foreign->refs==1);
    Q::setDefaultWorkQueue(nullptr);
    // If a later publisher took over, keep that publisher's slot too.
    assert(first.create());
    Q::setDefaultWorkQueue(foreign);
    first.close(); assert(Q::current==foreign && foreign->refs==1);
    Q::setDefaultWorkQueue(nullptr);foreign->release();
    // No network-controller reference yet, as on early initialization failure.
    assert(second.create() && second.get()==Q::current);
    second.close();
    assert(!Q::current && !Q::alive && Q::released==Q::created);
    std::puts("PASS factory failure, matching retry, idempotent create, overlap, base retain/free, "
              "foreign default before and after, early release; 5 queues, 0 live");
}
