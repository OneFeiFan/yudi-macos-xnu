/* SPDX-License-Identifier: MIT */
/* Partly from TurnipMetal, Copyright (c) 2026 yzddMr6 and contributors. */
/* TurnipMetal's kernel tests on the KGSL rings: the guest's classes, the wire
 * and the host's server are the real ones. KGSL is a model that follows the
 * rules the driver depends on, and complains when they are broken. */
#ifndef GPU_MACHINE_H
#define GPU_MACHINE_H
#include <cerrno>
#include <deque>
#include "GpuModel.h"
#include "GpuSpace.h"
#include "KgslRings.h"
#include "../host/serve.h"
#define __user
#include "../../../source/graphics/host/kgsl/msm_kgsl.h"

class Machine : public GpuModel {
public:
    KgslRings rings;
    int bells=0,ioctls=0;
    static inline bool snooping=true;                  /* the GPU may look into the CPU's caches */
    bool stale=false;                                  /* it says so, and reads memory all the same */
    bool eager=false;                                  /* the GPU runs jobs as they come */
    static constexpr uint64_t Base=UINT64_C(0x1000000000),Size=UINT64_C(0x3000000000);     /* KGSL's SVM region */
private:
    struct Object {uint64_t at,flags;std::vector<uint64_t> pages;};
    struct Job {uint32_t seq;std::vector<GpuIb> ibs;size_t next=0;};
    struct Context {unsigned priority=0;std::deque<Job> jobs;uint32_t queued=0;bool alive=false,killed=false;Progress progress;};
    std::map<uint32_t,Object> objects_;
    std::vector<Context> contexts_{1};
    std::deque<uint32_t> line_;                        /* contexts of equal priority, in order of submission */
    std::map<uint64_t,uint64_t> placed_;               /* the service's own page table */
    uint32_t next_id_=1;
    uint32_t hung_=0;                                  /* the context whose job never ends */
    std::vector<uint32_t> store_=std::vector<uint32_t>(8192);
    yg_shared *shared_=static_cast<yg_shared *>(std::aligned_alloc(4096,sizeof(yg_shared)));
    yg_host host_{};
    KgslPort port_;
    std::vector<uint8_t *> tables_;

    static Machine *self(void *c) {return static_cast<Machine *>(c);}
    uint32_t &word(uint32_t context,unsigned at) {return store_[context*10+at];}

    /* The walk of GpuModel reads tables from RAM, so the model keeps some. */
    uint64_t tablePage()
    {
        auto *p=static_cast<uint8_t *>(std::aligned_alloc(Page,Page));
        std::memset(p,0,Page);tables_.push_back(p);
        return ram.take(p,false);
    }
    void entry(uint64_t iova,uint64_t value)
    {
        uint64_t table=root_;
        for(unsigned level=1;;++level) {
            uint8_t *at=ram.at(table)+(iova>>(39-9*level)&511)*8;
            uint64_t next=0;std::memcpy(&next,at,8);
            if(level==3) {std::memcpy(at,&value,8);return;}
            if(!next) {if(!value)return;next=tablePage()|3;std::memcpy(at,&next,8);}
            table=next&UINT64_C(0xfffffff000);
        }
    }
    /* As the tablet's msm_kgsl.ko has it: which flags an import by address keeps, that a cache mode without the write-back bit takes the
     * snooping away, and that the GPU's address is the process's when that is asked for. */
    int import(kgsl_gpuobj_import &i)
    {
        if(i.type!=KGSL_USER_MEM_TYPE_ADDR)return -EINVAL;
        const uint64_t at=reinterpret_cast<const kgsl_gpuobj_import_useraddr *>(i.priv)->virtaddr,bytes=i.priv_len;
        uint64_t flags=i.flags&UINT64_C(0x19d00ff00);
        if(!(flags>>27&1))flags&=~uint64_t(KGSL_MEMFLAGS_IOCOHERENT);
        if(!snooping)flags&=~uint64_t(KGSL_MEMFLAGS_IOCOHERENT);
        CHECK(flags&KGSL_MEMFLAGS_USE_CPU_MAP);
        if(!bytes || (at|bytes)%Page || at<Base || bytes>Base+Size-at)return -EINVAL;
        for(const auto &[id,o]:objects_)if(at<o.at+o.pages.size()*Page && o.at<at+bytes)return -ENOMEM;
        Object o{at,flags,{}};
        for(uint64_t v=at;v<at+bytes;v+=Page) {
            const auto page=placed_.find(v);
            if(page==placed_.end())return -EFAULT;
            o.pages.push_back(page->second);
        }
        for(size_t k=0;k<o.pages.size();++k)entry(at+k*Page,o.pages[k]|3|(flags&KGSL_MEMFLAGS_GPUREADONLY?0x80:0));
        i.id=next_id_++;
        objects_.emplace(i.id,std::move(o));
        return 0;
    }
    int drop(uint32_t id)
    {
        const auto it=objects_.find(id);
        if(it==objects_.end())return -EINVAL;
        if(recovering)std::exchange(recovering,nullptr)();     /* KGSL waits for its own recovery */
        for(size_t k=0;k<it->second.pages.size();++k)entry(it->second.at+k*Page,0);
        for(size_t k=0;k<it->second.pages.size();++k)flushPage(it->second.at+k*Page);
        objects_.erase(it);
        return 0;
    }
    int command(kgsl_gpu_command &c)
    {
        if(c.context_id>=contexts_.size() || !contexts_[c.context_id].alive)return -EINVAL;
        Context &x=contexts_[c.context_id];
        if(x.killed)return -EDEADLK;
        if(int32_t(c.timestamp-x.queued)<=0)return -ERANGE;    /* numbers only grow */
        CHECK(c.flags==KGSL_CMDBATCH_SUBMIT_IB_LIST && c.numcmds);
        CHECK(x.jobs.size()<50);                       /* the ioctl would block here */
        Job job{c.timestamp,{},0};
        const auto *list=reinterpret_cast<const kgsl_command_object *>(c.cmdlist);
        for(unsigned i=0;i<c.numcmds;++i) {
            if(!(list[i].flags&KGSL_CMDLIST_IB) || !list[i].size || list[i].gpuaddr<Base)return -EINVAL;
            job.ibs.push_back({list[i].gpuaddr,uint32_t(list[i].size/4),0});
        }
        x.queued=c.timestamp;x.jobs.push_back(std::move(job));
        if(x.priority!=4)line_.push_back(c.context_id);
        asleep=false;                                  /* KGSL wakes the GPU by itself */
        look();
        return 0;
    }
    int ioctl(unsigned long request,void *arg)
    {
        ++ioctls;
        switch(request) {
        case IOCTL_KGSL_GPUOBJ_INFO: {
            auto &q=*static_cast<kgsl_gpuobj_info *>(arg);
            const Object &o=objects_.at(q.id);
            q.gpuaddr=o.at;q.flags=o.flags;return 0;
        }
        case IOCTL_KGSL_GPUOBJ_IMPORT: return import(*static_cast<kgsl_gpuobj_import *>(arg));
        case IOCTL_KGSL_GPUOBJ_FREE: return drop(static_cast<kgsl_gpuobj_free *>(arg)->id);
        case IOCTL_KGSL_GPU_COMMAND: return command(*static_cast<kgsl_gpu_command *>(arg));
        case IOCTL_KGSL_DRAWCTXT_CREATE: {
            auto &c=*static_cast<kgsl_drawctxt_create *>(arg);
            if(!(c.flags&KGSL_CONTEXT_USER_GENERATED_TS))return -EINVAL;
            c.drawctxt_id=uint32_t(contexts_.size());contexts_.emplace_back();
            contexts_.back().alive=true;contexts_.back().priority=(c.flags&KGSL_CONTEXT_PRIORITY_MASK)>>KGSL_CONTEXT_PRIORITY_SHIFT;
            word(c.drawctxt_id,2)=0;return 0;
        }
        case IOCTL_KGSL_CMDSTREAM_READTIMESTAMP_CTXTID: {
            auto &q=*static_cast<kgsl_cmdstream_readtimestamp_ctxtid *>(arg);
            CHECK(q.type==KGSL_TIMESTAMP_RETIRED);
            q.timestamp=word(q.context_id,2);return 0;
        }
        case IOCTL_KGSL_DRAWCTXT_DESTROY: {
            const uint32_t id=static_cast<kgsl_drawctxt_destroy *>(arg)->drawctxt_id;
            contexts_.at(id)={};std::erase(line_,id);return 0;
        }
        }
        CHECK(!"an ioctl the model does not know");
        return -ENOTTY;
    }
    static void bell(void *c)
    {
        Machine *m=self(c);
        ++m->bells;
        yg_awake(&m->host_);
        while(yg_step(&m->host_)>0) {}
        CHECK(yg_idle(&m->host_)==1 || m->shared_->lost);
        m->port_.answered();
        if(m->eager)while(m->step()) {}
    }
    /* The rings' own packets. */
    void own(const GpuIb &ib)
    {
        const auto wide=[&](uint64_t at) {return load(at)|uint64_t(load(at+4))<<32;};
        for(uint64_t at=ib.iova,end=at+ib.dwords*4;at<end;) {
            const uint32_t header=load(at),count=header&0x3fff,opcode=header>>16&0x7f;
            const auto odd=[](uint32_t v) {return ~uint32_t(__builtin_popcount(v))&1;};
            CHECK(header>>28==7 && (header>>15&1)==odd(count) && (header>>23&1)==odd(opcode) && at+4+count*4<=end);
            if(opcode==0x46) {                         /* CP_EVENT_WRITE7: a number, or the counter */
                const uint32_t what=load(at+4);
                CHECK((what&0xff)==0x31 && what>>27&1 && count==(what>>20&7?3:4));
                const uint64_t to=wide(at+8),now=counter(GpuNow());
                if(count==4)store(to,load(at+16));
                else {store(to,uint32_t(now));store(to+4,uint32_t(now>>32));}
            } else if(opcode==0x73) {                  /* CP_MEM_TO_MEM */
                CHECK(count==5 && !load(at+4));
                store(wide(at+8),stale?0:load(wide(at+16)));
            } else CHECK(opcode==0x17 || opcode==0x26);
            at+=4+count*4;
        }
    }
    /* The context the GPU works for: the highest priority with a job, else in order. */
    uint32_t look()
    {
        uint32_t on=0;
        for(uint32_t id=1;id<contexts_.size();++id)if(contexts_[id].priority==4 && !contexts_[id].jobs.empty())on=id;
        if(!on && !line_.empty())on=line_.front();
        if(on && !hung_)word(0,8)=on;
        return on;
    }
public:
    Machine()
    {
        root_=tablePage();
        std::memset(static_cast<void *>(shared_),0,sizeof *shared_);
        const yg_ops ops={this,[](void *c,unsigned long request,void *arg) {return self(c)->ioctl(request,arg);},
            [](void *c,uint64_t at,const yg_span *s,uint32_t n,uint64_t bytes) {
                for(uint32_t i=0;i<n;++i)for(uint64_t k=0;k<s[i].bytes;k+=Page,at+=Page,bytes-=Page) {
                    CHECK(ram.at(s[i].physical+k));    /* the guest owns every page it lends */
                    CHECK(self(c)->placed_.emplace(at,s[i].physical+k).second);
                }
                CHECK(!bytes);
                return 0;
            },
            [](void *c,uint64_t at,uint64_t bytes) {for(uint64_t v=at;v<at+bytes;v+=Page)CHECK(self(c)->placed_.erase(v)==1);},
            [](void *,uint32_t,uint32_t) {return 0;},[](void *) {}};
        CHECK(!yg_open(&host_,&ops,shared_,Base,Size));
        CHECK(yg_idle(&host_)==1);
        CHECK(!port_.start(shared_,bell,this) && !space.start(&port_) && !rings.start(&port_,&space));
    }
    ~Machine()
    {
        rings.close();
        yg_shut(&host_);
        CHECK(objects_.empty() && placed_.empty());    /* KGSL has nothing left of ours */
        for(uint8_t *p:tables_)std::free(p);
        std::free(shared_);
    }
    uint32_t onRing(unsigned ring) const {return rings.pending(ring);}
    bool step()
    {
        for(;;) {
            const uint32_t on=hung_?0:look();
            if(!eager)rings.look();                    /* then it is the submission that called this */
            if(!on)return false;
            Context &x=contexts_[on];
            Job &job=x.jobs.front();
            if(job.next==job.ibs.size()) {
                word(on,2)=job.seq;
                x.jobs.pop_front();if(x.priority!=4)line_.pop_front();
                look();
                yg_look(&host_);
                return true;
            }
            const GpuIb &ib=job.ibs[job.next];
            if(ib.iova-rings.fences().iova<rings.fences().bytes) {own(ib);++job.next;continue;}
            const Ran ran=runIb(ib.iova,ib.dwords,x.progress);
            if(ran==Ran::Hung)hung_=on;
            if(ran!=Ran::All)return false;
            ++job.next;
        }
    }
    /* KGSL's own recovery: the context the GPU hung in is dead, its numbers say that all is done. */
    void kill()
    {
        const uint32_t on=hung_?hung_:look();
        Context &x=contexts_.at(on);
        CHECK(on && !x.jobs.empty());
        x.killed=true;word(on,0)=word(on,2)=x.queued;x.jobs.clear();std::erase(line_,on);
        hung_=0;
        yg_look(&host_);
    }
    /* A recovery begins with KGSL's: it names the ring that hung. */
    void wipe() {if(hung_)kill();}
    yg_shared *shared() {return shared_;}
    KgslPort &port() {return port_;}
    const yg_host &host() const {return host_;}
    void ring_bell() {bell(this);}
    size_t objects() const {return objects_.size();}
    void restart() {hung_=0;tlb_.clear();CHECK(!rings.restart());}
};
#endif
