// SPDX-License-Identifier: MIT
// Narrow 26B123 interface. Never create a CoreCapture object, attempt to
// infer its callback structure or treat a log stream as a data stream.
class CCFaultReporter {
public:
    struct register_callback_t;
};
class CommonFaultReporter : public OSObject {
    OSDeclareAbstractStructors(CommonFaultReporter)
public:
    virtual IOReturn triggerFault(unsigned,const char *,unsigned,const char *,int,const char *) = 0;
    virtual IOReturn registerCallbacks(CCFaultReporter::register_callback_t *,unsigned,
                                       OSObject *,const char *) = 0;
    virtual IOReturn unregisterCallbacks(OSObject *) = 0;
};
static_assert(sizeof(CommonFaultReporter)==16, "26B123 reporter layout");

class YwRadioFaultReporter final : public CommonFaultReporter {
    OSDeclareDefaultStructors(YwRadioFaultReporter)
public:
    bool prepare() { return OSObject::init(); }
    // The common family reportFault formats a diagnostic and calls slot 39.
    // Only numerical fields belong in this offline diagnostic sink.
    IOReturn triggerFault(unsigned code,const char *,unsigned line,const char *,
                          int detail,const char *) override {
        IOLog("YudiWifi: fault code=%u line=%u detail=%d\n",code,line,detail);
        return kIOReturnSuccess;
    }
    IOReturn registerCallbacks(CCFaultReporter::register_callback_t *,unsigned,
                               OSObject *,const char *) override {
        return kIOReturnUnsupported;
    }
    IOReturn unregisterCallbacks(OSObject *) override {
        return kIOReturnUnsupported;
    }
};
OSDefineMetaClassAndStructors(YwRadioFaultReporter,CommonFaultReporter)

// IOService serializes start, stop and final free. Keep the original reference
// through parent stop. Only the family releases its additional attached retain.
class YwReportOwner {
    YwRadioFaultReporter *owned = nullptr;
    bool requested = false;
public:
    CommonFaultReporter *forDriver() {
        requested = true;
        return owned;
    }
    void close() {
        auto *old = owned;
        owned = nullptr;
        requested = false;
        if (old) old->release();
    }
    template<class Start, class Attached, class Stop>
    bool start(Start begin, Attached attached, Stop stop) {
        if (owned) return false;
        owned = new YwRadioFaultReporter;
        if (!owned || !owned->prepare()) {
            close();
            return false;
        }
        if (begin()) return true;
        // The nonvirtual getter assumes an initialized family expansion.
        // Do not touch it after an early start failure. Never stop twice.
        if (requested && attached()==owned) stop();
        close();
        return false;
    }
};
