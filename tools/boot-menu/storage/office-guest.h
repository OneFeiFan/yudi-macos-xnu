// SPDX-License-Identifier: APSL-2.0
#include <linux64/linux64.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSSerialize.h>
#include "office-abi.h"

// IORegistry pulls the current value on demand. No events on evdev, no extra
// polling and no work from inside XnuInput's keyboard or pen callbacks.
static bool officeSerialize(void *, void *, OSSerialize *stream)
{
    linux64_buf_req q = {nullptr, 0, 0};
    if (linux64_hook)
        linux64_call2(static_cast<enum linux64_call>(YUDI_OFFICE_READ),
                      reinterpret_cast<unsigned long>(&q), YUDI_OFFICE_ABI);
    auto word = q.result > 0 && q.result <= 0x7fffffff ? q.result : 0;
    auto *number = OSNumber::withNumber(static_cast<unsigned long long>(word), 32);
    if (!number) return false;
    bool ok = number->serialize(stream);
    number->release();
    return ok;
}

static void officePublish(IOService *entry)
{
    auto *property = OSSerializer::forTarget(nullptr, officeSerialize);
    if (!property) return;
    entry->setProperty("YudiOfficeStatus", property);
    property->release();
}
