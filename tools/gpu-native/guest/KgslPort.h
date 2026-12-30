/* SPDX-License-Identifier: MIT */
#ifndef KGSL_PORT_H
#define KGSL_PORT_H
#include "GpuPlatform.h"
#include "../wire.h"

/* The guest's end of the stream. */
class KgslPort {
    yg_shared *s_=nullptr;
    void (*bell_)(void *)=nullptr;
    void *context_=nullptr;
    GpuMutex calls_;                                   /* one answer at a time */
    GpuSpin lock_;                                     /* the stream: a job may come from any thread */
    uint64_t head_=0,ticket_=0;
    IOReturn put(yg_record &,const void *tail,size_t bytes,uint64_t *ticket);
public:
    enum : uint64_t {AnswerNs=UINT64_C(5000000000)};
    IOReturn start(yg_shared *,void (*bell)(void *),void *context);
    const yg_shared *shared() const {return s_;}
    bool lost() const {return __atomic_load_n(&s_->lost,__ATOMIC_ACQUIRE);}
    /* kIOReturnBusy: no room now. */
    IOReturn post(yg_record &,const void *tail,size_t bytes);
    /* Returns once the host has done it. May sleep. */
    IOReturn call(yg_record &,const void *tail,size_t bytes);
    void answered() {GpuWakeup(this);}                 /* the host's interrupt */
};
#endif
