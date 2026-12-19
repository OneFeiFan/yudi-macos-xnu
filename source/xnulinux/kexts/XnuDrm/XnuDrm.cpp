// SPDX-License-Identifier: APSL-2.0
// XnuDrm: the hosted macOS's door to the Linux host's GPU (the DRM bridge, gpu/xnu-drm). A process opens a user client
// (libxnudrm, inside Mesa's Venus driver); each of its requests is one host call (linux64_hostcall: LINUX64_CALL_HOSTCALL, xnu.ko,
// fki) answered by xnudrmd, the Linux service that owns the DRM render node. Buffer mappings come back as the physical
// pages Linux mapped, which this kext maps into the calling task: the process and the GPU share the memory, no copies.
//
// Processes open the user client on the Metal accelerator service (kexts/XnuCpuMetal names it as its IOUserClientClass):
// the sandbox profiles of processes that draw allow user clients of an IOAccelerator (system.sb's system-graphics) and
// refuse others ("IOUC ... failed MACF"). The class is named AGXDeviceUserClient, Apple GPUs' device user client, which
// the profiles that list classes by name admit too; no AGX kext is in the hosted collection, so the name is free. The
// XnuDrm service itself only says the bridge is there.
//
// Methods (IOConnectCallScalarMethod):
//   0 call(in_ptr, in_len, out_ptr, out_max) -> reply_len   a message for xnudrmd (xnudrm_proto.h), client id filled in
//   1 map(gem_handle, size) -> (user address, map id)        XNUDRM_MAP, then the pages mapped into the task
//   2 unmap(map id)
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <mach/kmod.h>
#include <sys/errno.h>
#include <libkern/copyio.h>
#include "../../gpu/xnu-drm/xnudrm_proto.h"
#include "../../gpu/xnu-m2v-remote/xr-window-abi.h"

extern "C" long linux64_hostcall(const void *req, unsigned long len, void *reply, unsigned long max);

// Alias pages: `groups` VM pages in a row, each standing for PAGE_SIZE / 4096 of `frames` in order; their physical address
// (0: none), and their end
extern "C" uint64_t linux64_alias_map(const uint64_t *frames, uint64_t groups);
extern "C" void linux64_alias_unmap(uint64_t alias, uint64_t groups);

static IOLock *gCallLock;	// one host call at a time (the bounce buffers are shared)
static uint8_t *gIn, *gOut;	// XNUDRM_MAX_MSG + header each

// A message to xnudrmd and its reply (both in gIn/gOut, under gCallLock). Returns the reply's length or -errno.
static long hostcall(unsigned long len)
{
	long r = linux64_hostcall(gIn, len, gOut, sizeof(xnudrm_hdr) + XNUDRM_MAX_MSG);
	if (r >= 0 && ((size_t)r < sizeof(xnudrm_hdr) || (size_t)r > sizeof(xnudrm_hdr) + XNUDRM_MAX_MSG || ((xnudrm_hdr *)gOut)->magic != XNUDRM_MAGIC)) r = -EPROTO;
	return r;
}

class XnuDrm : public IOService {
	OSDeclareDefaultStructors(XnuDrm)
public:
	bool start(IOService *provider) override;
};

class AGXDeviceUserClient : public IOUserClient {
	OSDeclareDefaultStructors(AGXDeviceUserClient)
	task_t fTask = nullptr;
	uint32_t fClient = 0;		// xnudrmd's client id (0: not open)
	struct Slot { uint64_t id; IOMemoryMap *map; IOMemoryDescriptor *md; uint64_t alias, groups; };
	IOLock *fLock = nullptr; // protects slots, never held across a host call
	Slot *fSlots = nullptr;
	unsigned fNSlots = 0;
	long simple(uint32_t op, uint64_t a0, uint64_t a1, xnudrm_hdr *reply);
	IOReturn doCall(IOExternalMethodArguments *a);
	IOReturn doMap(IOExternalMethodArguments *a);
	IOReturn doUnmap(IOExternalMethodArguments *a);
public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type) override;
	IOReturn clientClose() override;
	void free() override;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *arguments, IOExternalMethodDispatch *dispatch,
	    OSObject *target, void *reference) override;
};

OSDefineMetaClassAndStructors(XnuDrm, IOService)
OSDefineMetaClassAndStructors(AGXDeviceUserClient, IOUserClient)

static bool bridgeInit()
{
	if (gCallLock) return true;
	gIn = (uint8_t *)IOMallocData(sizeof(xnudrm_hdr) + XNUDRM_MAX_MSG);
	gOut = (uint8_t *)IOMallocData(sizeof(xnudrm_hdr) + XNUDRM_MAX_MSG);
	gCallLock = gIn && gOut ? IOLockAlloc() : nullptr;
	return gCallLock != nullptr;
}

bool XnuDrm::start(IOService *provider)
{
	if (!IOService::start(provider)) return false;
	if (!bridgeInit()) return false;
	setProperty("IOUserClientClass", "AGXDeviceUserClient");
	registerService();
	IOLog("XnuDrm: GPU bridge ready\n");
	return true;
}

bool AGXDeviceUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type)
{
	// only libxnudrm's opens (type 'XNDR'): Metal or anything else opening the accelerator gets no bridge client
	if (type != XNUDRM_CONNECT_TYPE) return false;
	if (!IOUserClient::initWithTask(owningTask, securityID, type)) return false;
	if (!bridgeInit()) return false;	// opened on the accelerator before XnuDrm started
	if (!(fLock = IOLockAlloc())) return false;
	fTask = owningTask;
	xnudrm_hdr r;
	long n = simple(XNUDRM_OPEN, XNUDRM_VERSION, PAGE_SIZE == 16384 ? XNUDRM_OPEN_ALIAS_16K : 0, &r);
	if (n < 0 || r.status) {
		IOLog("XnuDrm: xnudrmd did not open a client (%ld, %d)\n", n, n < 0 ? 0 : r.status);
		return false;
	}
	fClient = r.client;
	return true;
}

// A message without payload; the reply's header into *reply.
long AGXDeviceUserClient::simple(uint32_t op, uint64_t a0, uint64_t a1, xnudrm_hdr *reply)
{
	IOLockLock(gCallLock);
	xnudrm_hdr *h = (xnudrm_hdr *)gIn;
	*h = (xnudrm_hdr){ .magic = XNUDRM_MAGIC, .op = op, .client = fClient, .arg0 = a0, .arg1 = a1 };
	long n = hostcall(sizeof(*h));
	if (n >= 0) *reply = *(xnudrm_hdr *)gOut;
	IOLockUnlock(gCallLock);
	return n;
}

IOReturn AGXDeviceUserClient::doCall(IOExternalMethodArguments *a)
{
	user_addr_t in = a->scalarInput[0], out = a->scalarInput[2];
	uint64_t inlen = a->scalarInput[1], outmax = a->scalarInput[3];
	if (inlen < sizeof(xnudrm_hdr) || inlen > sizeof(xnudrm_hdr) + XNUDRM_MAX_MSG) return kIOReturnBadArgument;
	IOLockLock(gCallLock);
	IOReturn ret = kIOReturnSuccess;
	xnudrm_hdr *h = (xnudrm_hdr *)gIn;
	long n = -1;
	if (copyin(in, gIn, inlen)) { ret = kIOReturnVMError; goto out; }
	h->magic = XNUDRM_MAGIC;
	h->client = fClient;
	h->payload_len = (uint32_t)(inlen - sizeof(*h));
	if (h->op != XNUDRM_IOCTL && h->op != XNUDRM_FENCE_WAIT && h->op != XNUDRM_FENCE_CLOSE) { ret = kIOReturnUnsupported; goto out; }
	n = hostcall(inlen);
	if (n < 0) { IOLog("XnuDrm: host call failed (%ld)\n", n); ret = kIOReturnNotResponding; goto out; }
	if ((uint64_t)n > outmax) { ret = kIOReturnNoSpace; goto out; }
	if (copyout(gOut, out, n)) { ret = kIOReturnVMError; goto out; }
	a->scalarOutput[0] = n;
out:
	IOLockUnlock(gCallLock);
	return ret;
}

// The mapping of a slot, and what stood for its frames.
static void slotDrop(IOMemoryMap *map, IOMemoryDescriptor *md, uint64_t alias, uint64_t groups)
{
	if (map) map->release();	// unmaps from the task before the alias pages or Linux let go of the frames
	if (md) md->release();
	if (alias) linux64_alias_unmap(alias, groups);
}

IOReturn AGXDeviceUserClient::doMap(IOExternalMethodArguments *a)
{
	uint64_t handle = a->scalarInput[0], size = a->scalarInput[1];
	IOLockLock(gCallLock);
	xnudrm_hdr *h = (xnudrm_hdr *)gIn;
	*h = (xnudrm_hdr){ .magic = XNUDRM_MAGIC, .op = XNUDRM_MAP, .client = fClient, .arg0 = handle, .arg1 = size };
	long n = hostcall(sizeof(*h));
	xnudrm_hdr *r = (xnudrm_hdr *)gOut;
	if (n < 0 || r->status) {
		IOLockUnlock(gCallLock);
		IOLog("XnuDrm: map of handle %llu failed (%ld, %d)\n", handle, n, n < 0 ? 0 : r->status);
		return kIOReturnNoMemory;
	}
	if (handle == XR_SURFACE_MAP && n == (long)sizeof(*r) && !r->arg0 &&
	    r->arg1 == size && !r->payload_len && r->op == XNUDRM_MAP && r->client == fClient) {
		// A completed lookup with no backing is a local mirror fallback.
		IOLockUnlock(gCallLock);
		return kIOReturnNotFound;
	}
	uint64_t id = r->arg0;
	size_t avail = (size_t)n - sizeof(xnudrm_hdr);
	uint32_t nr = r->payload_len / sizeof(xnudrm_range);
	const xnudrm_range *rg = (const xnudrm_range *)(gOut + sizeof(xnudrm_hdr));
	IOReturn ret = kIOReturnSuccess;
	uint64_t bytes = 0, alias = 0, groups = 0;
	bool needsAlias = false;
	IOAddressRange *ranges = nullptr;
	uint64_t *frames = nullptr;
	IOMemoryDescriptor *md = nullptr;
	IOMemoryMap *map = nullptr;
	if (r->payload_len != avail || r->payload_len == 0 || (r->payload_len % sizeof(xnudrm_range)) != 0) ret = kIOReturnBadArgument;
	for (uint32_t i = 0; ret == kIOReturnSuccess && i < nr; i++) {
		if (!rg[i].pa || !rg[i].len || ((rg[i].pa | rg[i].len) & 0xfff) ||
		    rg[i].pa >= (1ull << 44) || rg[i].len > (1ull << 44) - rg[i].pa ||
		    rg[i].len > (1ull << 36) - bytes) {
			ret = kIOReturnBadArgument;
			break;
		}
		bytes += rg[i].len;
		if ((rg[i].pa | rg[i].len) & (PAGE_SIZE - 1)) needsAlias = true;
	}
	// Keep Linux's inner-shareable write-back mappings for both paths.
	// Linux's frames are 4 KB and lie wherever Linux has them. A task whose VM pages are larger takes several for a page,
	// and the kernel names a physical page by one number: the kernel's alias pages stand for each page's frames
	// (linux64_alias_map), and the mapping is of those
	// Already grouped runs (including scanout) need no alias metadata.
	if ((size && size != bytes) || (bytes & (PAGE_SIZE - 1))) ret = kIOReturnBadArgument;
	if (ret == kIOReturnSuccess && needsAlias) {
		if (PAGE_SIZE != 16384) {
			IOLog("XnuDrm: handle %llu: %llu bytes are not whole VM pages\n", handle, bytes);
			ret = kIOReturnBadArgument;
		} else if (!(frames = (uint64_t *)IOMallocData(bytes / 4096 * sizeof(uint64_t)))) {
			ret = kIOReturnNoMemory;
		} else {
			uint64_t f = 0;
			for (uint32_t i = 0; i < nr; i++) for (uint64_t o = 0; o < rg[i].len; o += 4096) frames[f++] = rg[i].pa + o;
		}
	} else if (ret == kIOReturnSuccess) {
		if (!(ranges = (IOAddressRange *)IOMallocData(nr * sizeof(IOAddressRange)))) ret = kIOReturnNoMemory;
		else for (uint32_t i = 0; i < nr; i++) ranges[i] = (IOAddressRange){ rg[i].pa, rg[i].len };
	}
	IOLockUnlock(gCallLock);

	// Linux's pages, outside of XNU's own memory: normal cacheable memory, as Linux maps them (the host keeps blob memory
	// coherent with the GPU)
	IOOptionBits opts = kIODirectionInOut;
	opts |= kIOMemoryTypePhysical64;
	opts |= kIOMemoryMapperNone;
	if (frames) {
		groups = bytes / PAGE_SIZE;
		alias = linux64_alias_map(frames, groups);
		IOFreeData(frames, bytes / 4096 * sizeof(uint64_t));
		if (alias) {
			IOAddressRange all = { alias, bytes };
			md = IOMemoryDescriptor::withAddressRanges(&all, 1, opts, nullptr);
		} else {
			IOLog("XnuDrm: handle %llu: no alias pages for %llu bytes\n", handle, bytes);
		}
	} else if (ranges) {
		md = IOMemoryDescriptor::withAddressRanges(ranges, nr, opts, nullptr);
		IOFreeData(ranges, nr * sizeof(IOAddressRange));
	}
	if (ret == kIOReturnSuccess && md) map = md->createMappingInTask(fTask, 0, kIOMapAnywhere | kIOMapCopybackInnerCache);
	if (ret == kIOReturnSuccess && !map) ret = kIOReturnNoMemory;
	unsigned i = 0;
	const uint64_t address = map ? map->getAddress() : 0;
	if (ret == kIOReturnSuccess) {
		IOLockLock(fLock);
		for (i = 0; i < fNSlots && fSlots[i].map; i++) ;
		if (i == fNSlots) {
			unsigned nn = fNSlots ? fNSlots * 2 : 64;
			Slot *s = (Slot *)IOMallocZeroData(nn * sizeof(Slot));
			if (s) {
				if (fSlots) { memcpy(s, fSlots, fNSlots * sizeof(Slot)); IOFreeData(fSlots, fNSlots * sizeof(Slot)); }
				fSlots = s; fNSlots = nn;
			} else {
				ret = kIOReturnNoMemory;
			}
		}
		if (ret == kIOReturnSuccess) fSlots[i] = (Slot){ id, map, md, alias, groups };
		IOLockUnlock(fLock);
	}
	if (ret != kIOReturnSuccess) {
		slotDrop(map, md, alias, groups);
		xnudrm_hdr ur;
		long rc = simple(XNUDRM_UNMAP, id, 0, &ur);
		if (rc < 0 || ur.status) IOLog("XnuDrm: failed to discard map %llu (%ld, %d)\n", id, rc, rc < 0 ? 0 : ur.status);
		return ret;
	}
	a->scalarOutput[0] = address;
	a->scalarOutput[1] = id;
	return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::doUnmap(IOExternalMethodArguments *a)
{
	uint64_t id = a->scalarInput[0];
	Slot found = {};
	IOLockLock(fLock);
	for (unsigned i = 0; i < fNSlots && !found.map; i++) {
		if (fSlots[i].map && fSlots[i].id == id) {
			found = fSlots[i];
			fSlots[i] = (Slot){};
		}
	}
	IOLockUnlock(fLock);
	if (!found.map) return kIOReturnBadArgument;
	slotDrop(found.map, found.md, found.alias, found.groups);
	xnudrm_hdr r;
	simple(XNUDRM_UNMAP, id, 0, &r);
	return kIOReturnSuccess;
}

IOReturn AGXDeviceUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *a, IOExternalMethodDispatch *,
    OSObject *, void *)
{
	switch (selector) {
	case 0: if (a->scalarInputCount != 4 || a->scalarOutputCount != 1) return kIOReturnBadArgument; return doCall(a);
	case 1: if (a->scalarInputCount != 2 || a->scalarOutputCount != 2) return kIOReturnBadArgument; return doMap(a);
	case 2: if (a->scalarInputCount != 1) return kIOReturnBadArgument; return doUnmap(a);
	}
	return kIOReturnUnsupported;
}

IOReturn AGXDeviceUserClient::clientClose()
{
	IOLockLock(fLock);
	for (unsigned i = 0; i < fNSlots; i++) {
		if (fSlots[i].map) { slotDrop(fSlots[i].map, fSlots[i].md, fSlots[i].alias, fSlots[i].groups); fSlots[i] = (Slot){}; }
	}
	IOLockUnlock(fLock);
	if (fClient) {
		xnudrm_hdr r;
		simple(XNUDRM_CLOSE, 0, 0, &r);	// xnudrmd drops the client's mappings, fences and DRM file
		fClient = 0;
	}
	terminate();
	return kIOReturnSuccess;
}

void AGXDeviceUserClient::free()
{
	if (fSlots) IOFreeData(fSlots, fNSlots * sizeof(Slot));
	if (fLock) IOLockFree(fLock);
	IOUserClient::free();
}

extern "C" {
kern_return_t native_kext_start(kmod_info_t *, void *) { return KERN_SUCCESS; }
kern_return_t native_kext_stop(kmod_info_t *, void *) { return KERN_SUCCESS; }
}
