// SPDX-License-Identifier: MIT
// Option records used by 26B123 IO80211Controller::setupLQMLogging. They
// are caller-owned descriptors, not CC object layouts. The build checks
// their size, offsets and nonzero values against that family in the KC.
struct alignas(8) CCPipeOptions {
    unsigned word[9];
    char title[256], label[256];
    unsigned capacity, mode;
    unsigned char unused[24];
    char group[256];
    unsigned char reserved[12];
};
struct alignas(8) CCStreamOptions {
    unsigned type, unused;
    unsigned levels[2];
    unsigned char padding[72];
    char label[240];
    unsigned char reserved[528];
};
static_assert(sizeof(CCPipeOptions)==0x350 &&
              __builtin_offsetof(CCPipeOptions,title)==0x24 &&
              __builtin_offsetof(CCPipeOptions,label)==0x124 &&
              __builtin_offsetof(CCPipeOptions,capacity)==0x224 &&
              __builtin_offsetof(CCPipeOptions,group)==0x244, "26B123 pipe");
static_assert(sizeof(CCStreamOptions)==0x358 &&
              __builtin_offsetof(CCStreamOptions,levels)==8 &&
              __builtin_offsetof(CCStreamOptions,label)==0x58, "26B123 log stream");

#ifndef YW_LOG_REPLAY
// Borrowed classes. Only their real factories allocate storage. The concrete
// CCLogPipe inherits both methods below from CCPipe in this fileset.
struct CCPipe : public IOService {
public:
    static CCPipe *withOwnerNameCapacity(IOService *,const char *,const char *,
                                         const CCPipeOptions *);
    bool startPipe();
    void stopPipe();
};
class CCStream : public IOService {};
class CCLogStream : public CCStream {
public:
    static CCLogStream *withPipeAndName(CCPipe *,const char *,const CCStreamOptions *);
};
#endif

class YwControllerLog {
    struct Options { CCPipeOptions pipe; CCStreamOptions log; };
    CCPipe *pipe = nullptr;
    CCLogStream *stream = nullptr;
    bool attempted = false;

    bool open(IOService *owner) {
        // A different driver may already own the unretained global. Do
        // not call family start in that case: it would replace the pointer.
        if (!owner || IO80211Controller::getGlobalLogger()) return false;
        auto *o=static_cast<Options *>(IOMallocZero(sizeof(Options)));
        if (!o) return false;
        o->pipe.word[2]=1;
        o->pipe.word[4]=0x20000;
        o->pipe.word[6]=0x10000;
        o->pipe.word[8]=1000;
        o->pipe.capacity=0x400000;
        o->pipe.mode=2;
        const char name[]="YudiRadio";
        __builtin_memcpy(o->pipe.title,name,sizeof(name));
        __builtin_memcpy(o->pipe.label,name,sizeof(name));
        __builtin_memcpy(o->pipe.group,"WiFi",5);
        o->log.levels[0]=o->log.levels[1]=~0u;
        __builtin_memcpy(o->log.label,name,sizeof(name));
        pipe=CCPipe::withOwnerNameCapacity(owner,"org.xnulinux.driver.XnuEthernet",
                                           "YudiRadio",&o->pipe);
        if (pipe) stream=CCLogStream::withPipeAndName(pipe,"YudiRadio",&o->log);
        attempted=stream!=nullptr;
        bool active=attempted && pipe->startPipe();
        IOFree(o,sizeof(Options));
        // The factory can run provider callbacks. It is still too early
        // for our family to publish, so refuse any owner seen here.
        if (!active || IO80211Controller::getGlobalLogger()) {
            close();
            return false;
        }
        return true;
    }
    bool published() const {
        return stream && IO80211Controller::getGlobalLogger()==stream;
    }
public:
    CCLogStream *get() const { return stream; }

    void close() {
        if (published()) IO80211Controller::setGlobalLogger(nullptr);
        auto *p=pipe;
        auto *s=stream;
        bool stop=attempted;
        pipe=nullptr;
        stream=nullptr;
        attempted=false;
        // startPipe can fail after attaching. stopPipe is also valid on
        // failed start (the same fileset's detach checks for null owner).
        if (stop) p->stopPipe();
        if (p) p->release();
        if (s) s->release();
    }

    template<class Begin, class End>
    bool start(IOService *owner, Begin begin, End end) {
        if (pipe) return false;
        if (!open(owner)) {
            IOLog("YudiWifi: CoreCapture log unavailable before parent start\n");
            return false;
        }
        bool stopped=false;
        auto unwind=[&] {
            if (!stopped) { stopped=true; end(); }
        };
        if (begin(unwind)) return true;
        // Publication proves the family retained its provider and reached
        // the monitor. Earlier failures must not invoke parent stop.
        bool reached=published();
        if (reached && !stopped) unwind();
        IOLog("YudiWifi: controller start failed logger=%u stopped=%u\n",
              (unsigned)reached,(unsigned)stopped);
        close();
        return false;
    }
};
