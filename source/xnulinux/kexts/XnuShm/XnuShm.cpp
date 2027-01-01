// SPDX-License-Identifier: APSL-2.0
// XnuShm: 64 KiB of memory that a process of the hosted system and a process of the Linux host both map.
//
// This yudi variant only maps the host-owned audio block. Use the same
// physical mapping and CPU cache mode as XnuDrm for ordinary host pages.
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <mach/kmod.h>
#include <sys/kauth.h>

#include <linux64/linux64.h>
#define YUDI_AUDIO_GUEST 1
#include "audio-abi.h"

namespace {
IOMemoryDescriptor *gShared;
}

class XnuShm : public IOService {
	OSDeclareDefaultStructors(XnuShm)
public:
	bool start(IOService *provider) override;
};

class XnuShmUserClient : public IOUserClient {
	OSDeclareDefaultStructors(XnuShmUserClient)
public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type) override;
	IOReturn clientMemoryForType(UInt32 type, IOOptionBits *options, IOMemoryDescriptor **memory) override;
	IOReturn clientClose() override;
};

OSDefineMetaClassAndStructors(XnuShm, IOService)
OSDefineMetaClassAndStructors(XnuShmUserClient, IOUserClient)

bool XnuShm::start(IOService *provider)
{
	if (!IOService::start(provider)) return false;
	struct ra_offer area;
	if (gShared || !ra_query(&area)) return false;
	IOAddressRange range = {area.pa, area.bytes};
	IOOptionBits options = kIODirectionInOut;
	options |= kIOMemoryTypePhysical64;
	options |= kIOMemoryMapperNone;
	IOMemoryDescriptor *md = IOMemoryDescriptor::withAddressRanges(&range, 1, options, nullptr);
	if (!md) return false;
	gShared = md;
	setProperty("IOUserClientClass", "XnuShmUserClient");
	registerService();
	IOLog("XnuShm: %u bytes shared with the host\n", area.bytes);
	return true;
}

bool XnuShmUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type)
{
	uid_t uid = kauth_cred_getuid(kauth_cred_get());
	if (uid != 0 && uid != 202) return false;	// 202: _coreaudiod
	return IOUserClient::initWithTask(owningTask, securityID, type);
}

IOReturn XnuShmUserClient::clientMemoryForType(UInt32 type, IOOptionBits *options, IOMemoryDescriptor **memory)
{
	if (type != 0 || !gShared || !options || !memory) return kIOReturnBadArgument;
	*options = (*options & ~kIOMapCacheMask) | kIOMapCopybackInnerCache;
	gShared->retain();
	*memory = gShared;
	return kIOReturnSuccess;
}

IOReturn XnuShmUserClient::clientClose()
{
	terminate();
	return kIOReturnSuccess;
}

extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
