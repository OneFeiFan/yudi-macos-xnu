// SPDX-License-Identifier: GPL-2.0-only
// XnuAudio: the hosted macOS's sound output. An AudioServerPlugIn (coreaudiod's user-space driver interface) with one
// device and one stereo 48 kHz float stream. What is mixed into it goes as s16 frames into a ring in the memory
// kexts/XnuShm shares with the host (xnu-sound.h), where the host's player takes it. The device's clock is the host
// clock (mach_absolute_time).
#include <CoreAudio/AudioServerPlugIn.h>
#include <IOKit/IOKitLib.h>
#include <mach/mach_time.h>
#include <math.h>
#include <os/log.h>
#include <pthread.h>
#include <string.h>
#include "xnu-sound.h"

enum { kDevice = 2, kStream = 3, kVolume = 4, kMute = 5, kRate = XNU_SOUND_RATE, kChannels = 2, kPeriod = 16384 };

static pthread_mutex_t gLock = PTHREAD_MUTEX_INITIALIZER;
static _Atomic UInt32 gRunning;          // StartIO count
static UInt64 gAnchor, gPeriods; // host time of sample 0, zero time stamps passed
static double gTicksPerPeriod;
static UInt64 gSeed;
static _Atomic float gLevel = 1.0f;
static _Atomic UInt32 gMuted;

static AudioStreamBasicDescription format(void)
{
    return (AudioStreamBasicDescription){ kRate, kAudioFormatLinearPCM, kAudioFormatFlagsNativeFloatPacked,
                                          4 * kChannels, 1, 4 * kChannels, kChannels, 32, 0 };
}

static struct xnu_sound *gShared;
static io_connect_t gConnection = IO_OBJECT_NULL;
// Only the control path may wait. StopIO drops the published pointer before
// unmapping. Never issue an IOKit call or block in the real-time mix callback.
static pthread_mutex_t gMixLock = PTHREAD_MUTEX_INITIALIZER;

static OSStatus hostOpen(void)   // XnuShm's memory, which the host's player maps too
{
    io_service_t sv = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("XnuShm"));
    io_connect_t c = IO_OBJECT_NULL; mach_vm_address_t at = 0; mach_vm_size_t size = 0;
    kern_return_t r = sv ? IOServiceOpen(sv, mach_task_self(), 0, &c) : kIOReturnNotFound;
    if (sv) IOObjectRelease(sv);
    if (!r) r = IOConnectMapMemory64(c, 0, mach_task_self(), &at, &size, kIOMapAnywhere);
    if (!r && (!at || size != XNU_SOUND_BYTES)) {
        if (at) IOConnectUnmapMemory64(c, 0, mach_task_self(), at);
        r = kIOReturnNoSpace;
    }
    if (r) {
        if (c) IOServiceClose(c);
        os_log_error(OS_LOG_DEFAULT, "XnuAudio: output unavailable (%#x)", r);
        return kAudioHardwareNotReadyError;
    }
    gConnection = c;
    struct xnu_sound *ring = (struct xnu_sound *)at;
    pthread_mutex_lock(&gMixLock);
    atomic_fetch_add(&ring->runs, 1);
    atomic_store_explicit(&ring->magic, XNU_SOUND_MAGIC, memory_order_release);
    gShared = ring;
    pthread_mutex_unlock(&gMixLock);
    return 0;
}

static OSStatus hostClose(void)
{
    pthread_mutex_lock(&gMixLock);
    struct xnu_sound *ring = gShared;
    gShared = NULL;
    atomic_store_explicit(&ring->magic, 0, memory_order_release);
    pthread_mutex_unlock(&gMixLock);
    kern_return_t unmap = IOConnectUnmapMemory64(gConnection, 0, mach_task_self(), (mach_vm_address_t)ring);
    kern_return_t close = IOServiceClose(gConnection);
    gConnection = IO_OBJECT_NULL;
    return unmap || close ? kAudioHardwareUnspecifiedError : 0;
}

// ---- properties: one function fills the value; the size and existence queries call it on a scratch buffer
static _Atomic(AudioServerPlugInHostRef) gHost;

static Float32 toDB(Float32 level)
{
    return level <= 0 ? -96.0f : level >= 1 ? 0 : fmaxf(-96.0f, 20.0f * log10f(level));
}

static Float32 toLevel(Float32 db)
{
    return db <= -96.0f ? 0 : db >= 0 ? 1 : powf(10.0f, db / 20.0f);
}

// The device owns one stream and two independent main-output controls.
// Include derived classes when the HAL asks for only a subset of children.
static OSStatus children(UInt32 bytes, const void *filter, UInt32 *size, void *out)
{
    if (bytes % sizeof(AudioClassID) || (bytes && !filter)) return kAudioHardwareBadPropertySizeError;
    bool stream = !bytes, volume = !bytes, mute = !bytes;
    for (UInt32 i = 0; i < bytes / sizeof(AudioClassID); ++i) {
        switch (((const AudioClassID *)filter)[i]) {
        case kAudioObjectClassID: stream = volume = mute = true; break;
        case kAudioStreamClassID: stream = true; break;
        case kAudioControlClassID: volume = mute = true; break;
        case kAudioLevelControlClassID:
        case kAudioVolumeControlClassID: volume = true; break;
        case kAudioBooleanControlClassID:
        case kAudioMuteControlClassID: mute = true; break;
        }
    }
    AudioObjectID ids[3];
    UInt32 count = 0;
    if (stream) ids[count++] = kStream;
    if (volume) ids[count++] = kVolume;
    if (mute) ids[count++] = kMute;
    *size = count * sizeof(AudioObjectID);
    memcpy(out, ids, *size);
    return 0;
}

static bool writable(AudioObjectID o, const AudioObjectPropertyAddress *a)
{
    if (a->mScope != kAudioObjectPropertyScopeGlobal || a->mElement != kAudioObjectPropertyElementMain)
        return false;
    return (o == kMute && a->mSelector == kAudioBooleanControlPropertyValue) ||
           (o == kVolume && (a->mSelector == kAudioLevelControlPropertyScalarValue ||
                             a->mSelector == kAudioLevelControlPropertyDecibelValue));
}

#define PUT(type, ...) do { type v_[] = { __VA_ARGS__ }; *size = sizeof v_; memcpy(out, v_, sizeof v_); return 0; } while (0)

static OSStatus value(AudioObjectID object, const AudioObjectPropertyAddress *a, UInt32 qualifierSize, const void *qualifier,
                      UInt32 *size, void *out)
{
    const bool output = a->mScope == kAudioObjectPropertyScopeGlobal || a->mScope == kAudioObjectPropertyScopeOutput;
    switch (object) {
    case kAudioObjectPlugInObject:
        switch (a->mSelector) {
        case kAudioObjectPropertyBaseClass: PUT(AudioClassID, kAudioObjectClassID);
        case kAudioObjectPropertyClass: PUT(AudioClassID, kAudioPlugInClassID);
        case kAudioObjectPropertyOwner: PUT(AudioObjectID, kAudioObjectUnknown);
        case kAudioObjectPropertyManufacturer: PUT(CFStringRef, CFSTR("xnulinux"));
        case kAudioObjectPropertyOwnedObjects:
        case kAudioPlugInPropertyDeviceList: PUT(AudioObjectID, kDevice);
        case kAudioPlugInPropertyTranslateUIDToDevice:
            if (qualifierSize != sizeof(CFStringRef)) return kAudioHardwareBadPropertySizeError;
            PUT(AudioObjectID, CFEqual(*(CFStringRef *)qualifier, CFSTR("XnuAudio:0")) ? kDevice : kAudioObjectUnknown);
        case kAudioPlugInPropertyResourceBundle: PUT(CFStringRef, CFSTR(""));
        }
        break;
    case kDevice:
        switch (a->mSelector) {
        case kAudioObjectPropertyBaseClass: PUT(AudioClassID, kAudioObjectClassID);
        case kAudioObjectPropertyClass: PUT(AudioClassID, kAudioDeviceClassID);
        case kAudioObjectPropertyOwner: PUT(AudioObjectID, kAudioObjectPlugInObject);
        case kAudioObjectPropertyName: PUT(CFStringRef, CFSTR("平板扬声器"));
        case kAudioObjectPropertyManufacturer: PUT(CFStringRef, CFSTR("xnulinux"));
        case kAudioDevicePropertyDeviceUID: PUT(CFStringRef, CFSTR("XnuAudio:0"));
        case kAudioDevicePropertyModelUID: PUT(CFStringRef, CFSTR("XnuAudio"));
        case kAudioDevicePropertyTransportType: PUT(UInt32, kAudioDeviceTransportTypeVirtual);
        case kAudioDevicePropertyRelatedDevices: PUT(AudioObjectID, kDevice);
        case kAudioDevicePropertyClockDomain: PUT(UInt32, 0);
        case kAudioDevicePropertyDeviceIsAlive: PUT(UInt32, 1);
        case kAudioDevicePropertyDeviceIsRunning: PUT(UInt32, gRunning != 0);
        case kAudioDevicePropertyDeviceCanBeDefaultDevice:
        case kAudioDevicePropertyDeviceCanBeDefaultSystemDevice: PUT(UInt32, output);
        case kAudioDevicePropertyLatency:
        case kAudioDevicePropertySafetyOffset: PUT(UInt32, 0);
        case kAudioObjectPropertyOwnedObjects:
            if (!output) { *size = 0; return 0; }
            return children(qualifierSize, qualifier, size, out);
        case kAudioDevicePropertyStreams:
            if (!output) { *size = 0; return 0; }
            PUT(AudioObjectID, kStream);
        case kAudioObjectPropertyControlList:
            if (!output) { *size = 0; return 0; }
            PUT(AudioObjectID, kVolume, kMute);
        case kAudioDevicePropertyNominalSampleRate: PUT(Float64, kRate);
        case kAudioDevicePropertyAvailableNominalSampleRates: PUT(AudioValueRange, { kRate, kRate });
        case kAudioDevicePropertyIsHidden: PUT(UInt32, 0);
        case kAudioDevicePropertyPreferredChannelsForStereo: PUT(UInt32, 1, 2);
        case kAudioDevicePropertyZeroTimeStampPeriod: PUT(UInt32, kPeriod);
        case kAudioDevicePropertyPreferredChannelLayout: {
            struct { AudioChannelLayout l; AudioChannelDescription second; } v = {
                .l = { .mChannelLayoutTag = kAudioChannelLayoutTag_UseChannelDescriptions, .mNumberChannelDescriptions = 2,
                       .mChannelDescriptions = { { .mChannelLabel = kAudioChannelLabel_Left } } },
                .second = { .mChannelLabel = kAudioChannelLabel_Right } };
            *size = offsetof(AudioChannelLayout, mChannelDescriptions) + 2 * sizeof(AudioChannelDescription);
            memcpy(out, &v, *size); return 0;
        }
        }
        break;
    case kVolume:
    case kMute:
        if (a->mScope != kAudioObjectPropertyScopeGlobal || a->mElement != kAudioObjectPropertyElementMain)
            break;
        switch (a->mSelector) {
        case kAudioObjectPropertyBaseClass:
            PUT(AudioClassID, object == kVolume ? kAudioLevelControlClassID : kAudioBooleanControlClassID);
        case kAudioObjectPropertyClass:
            PUT(AudioClassID, object == kVolume ? kAudioVolumeControlClassID : kAudioMuteControlClassID);
        case kAudioObjectPropertyOwner: PUT(AudioObjectID, kDevice);
        case kAudioObjectPropertyOwnedObjects: *size = 0; return 0;
        case kAudioControlPropertyScope: PUT(UInt32, kAudioObjectPropertyScopeOutput);
        case kAudioControlPropertyElement: PUT(UInt32, kAudioObjectPropertyElementMain);
        }
        if (object == kMute) {
            if (a->mSelector == kAudioBooleanControlPropertyValue) PUT(UInt32, atomic_load(&gMuted));
            break;
        }
        switch (a->mSelector) {
        case kAudioLevelControlPropertyScalarValue: PUT(Float32, atomic_load(&gLevel));
        case kAudioLevelControlPropertyDecibelValue: PUT(Float32, toDB(atomic_load(&gLevel)));
        case kAudioLevelControlPropertyDecibelRange: PUT(AudioValueRange, { -96.0, 0.0 });
        case kAudioLevelControlPropertyConvertScalarToDecibels:
        case kAudioLevelControlPropertyConvertDecibelsToScalar:
            PUT(Float32, 0); // size queries only. getData converts the caller's in-out Float32.
        }
        break;
    case kStream:
        switch (a->mSelector) {
        case kAudioObjectPropertyBaseClass: PUT(AudioClassID, kAudioObjectClassID);
        case kAudioObjectPropertyClass: PUT(AudioClassID, kAudioStreamClassID);
        case kAudioObjectPropertyOwner: PUT(AudioObjectID, kDevice);
        case kAudioObjectPropertyOwnedObjects: *size = 0; return 0;
        case kAudioStreamPropertyIsActive: PUT(UInt32, 1);
        case kAudioStreamPropertyDirection: PUT(UInt32, 0);
        case kAudioStreamPropertyTerminalType: PUT(UInt32, kAudioStreamTerminalTypeSpeaker);
        case kAudioStreamPropertyStartingChannel: PUT(UInt32, 1);
        case kAudioStreamPropertyLatency: PUT(UInt32, 0);
        case kAudioStreamPropertyVirtualFormat:
        case kAudioStreamPropertyPhysicalFormat: PUT(AudioStreamBasicDescription, format());
        case kAudioStreamPropertyAvailableVirtualFormats:
        case kAudioStreamPropertyAvailablePhysicalFormats: PUT(AudioStreamRangedDescription, { format(), { kRate, kRate } });
        }
        break;
    default:
        return kAudioHardwareBadObjectError;
    }
    return kAudioHardwareUnknownPropertyError;
}

static Boolean hasProperty(AudioServerPlugInDriverRef d, AudioObjectID o, pid_t p, const AudioObjectPropertyAddress *a)
{
    char scratch[512]; UInt32 size; CFStringRef none = CFSTR("");
    return value(o, a, a->mSelector == kAudioPlugInPropertyTranslateUIDToDevice ? sizeof none : 0, &none, &size, scratch) == 0;
}

static OSStatus isSettable(AudioServerPlugInDriverRef d, AudioObjectID o, pid_t p, const AudioObjectPropertyAddress *a, Boolean *out)
{
    char scratch[512]; UInt32 size; CFStringRef none = CFSTR("");
    *out = writable(o, a);
    return value(o, a, a->mSelector == kAudioPlugInPropertyTranslateUIDToDevice ? sizeof none : 0, &none, &size, scratch);
}

static OSStatus dataSize(AudioServerPlugInDriverRef d, AudioObjectID o, pid_t p, const AudioObjectPropertyAddress *a, UInt32 qs,
                         const void *q, UInt32 *out)
{
    char scratch[512]; CFStringRef none = CFSTR("");
    if (!q && a->mSelector == kAudioPlugInPropertyTranslateUIDToDevice)
        return value(o, a, sizeof none, &none, out, scratch);
    return value(o, a, qs, q, out, scratch);
}

static OSStatus getData(AudioServerPlugInDriverRef d, AudioObjectID o, pid_t p, const AudioObjectPropertyAddress *a, UInt32 qs,
                        const void *q, UInt32 size, UInt32 *outSize, void *out)
{
    char scratch[512]; UInt32 full;
    OSStatus e = value(o, a, qs, q, &full, scratch);
    if (e) return e;
    if (o == kVolume || o == kMute) {
        if (size < full || (full && !out)) return kAudioHardwareBadPropertySizeError;
        if (!full) { *outSize = 0; return 0; }
        if (a->mSelector == kAudioLevelControlPropertyConvertScalarToDecibels ||
            a->mSelector == kAudioLevelControlPropertyConvertDecibelsToScalar) {
            Float32 x;
            memcpy(&x, out, sizeof x);
            if (!isfinite(x)) return kAudioHardwareIllegalOperationError;
            x = a->mSelector == kAudioLevelControlPropertyConvertScalarToDecibels ? toDB(x) : toLevel(x);
            memcpy(scratch, &x, sizeof x);
        }
    }
    *outSize = full < size ? full : size;   // a caller with room for fewer items of a list gets the first ones
    memcpy(out, scratch, *outSize);
    return 0;
}

static OSStatus setData(AudioServerPlugInDriverRef d, AudioObjectID o, pid_t p, const AudioObjectPropertyAddress *a, UInt32 qs,
                        const void *q, UInt32 size, const void *data)
{
    if (writable(o, a)) {
        if (!data || size != (o == kVolume ? sizeof(Float32) : sizeof(UInt32)))
            return kAudioHardwareBadPropertySizeError;
        AudioObjectPropertyAddress changed[2] = { *a, *a };
        UInt32 count = 1;
        if (o == kMute) {
            UInt32 mute;
            memcpy(&mute, data, sizeof mute);
            if (mute > 1) return kAudioHardwareIllegalOperationError;
            if (atomic_exchange(&gMuted, mute) == mute) return 0;
        } else {
            Float32 x;
            memcpy(&x, data, sizeof x);
            if (!isfinite(x)) return kAudioHardwareIllegalOperationError;
            if (a->mSelector == kAudioLevelControlPropertyDecibelValue) x = toLevel(x);
            else x = fminf(1.0f, fmaxf(0.0f, x));
            if (atomic_exchange(&gLevel, x) == x) return 0;
            changed[0].mSelector = kAudioLevelControlPropertyScalarValue;
            changed[1].mSelector = kAudioLevelControlPropertyDecibelValue;
            count = 2;
        }
        AudioServerPlugInHostRef host = atomic_load(&gHost);
        if (host) host->PropertiesChanged(host, o, count, changed);
        return 0;
    }
    AudioStreamBasicDescription f = format();   // setting what is already set is accepted: clients do it
    if (o == kDevice && a->mSelector == kAudioDevicePropertyNominalSampleRate && size == sizeof(Float64))
        return *(const Float64 *)data == kRate ? 0 : kAudioHardwareIllegalOperationError;
    if (o == kStream && (a->mSelector == kAudioStreamPropertyVirtualFormat || a->mSelector == kAudioStreamPropertyPhysicalFormat) &&
        size == sizeof f)
        return memcmp(data, &f, sizeof f) ? kAudioDeviceUnsupportedFormatError : 0;
    return kAudioHardwareUnsupportedOperationError;
}

// ---- IO
static OSStatus startIO(AudioServerPlugInDriverRef d, AudioObjectID o, UInt32 client)
{
    if (o != kDevice) return kAudioHardwareBadObjectError;
    pthread_mutex_lock(&gLock);
    if (!gRunning) {
        OSStatus err = hostOpen();
        if (err) {
            pthread_mutex_unlock(&gLock);
            return err;
        }
        mach_timebase_info_data_t tb; mach_timebase_info(&tb);
        gTicksPerPeriod = (double)kPeriod / kRate * 1e9 * tb.denom / tb.numer;
        gAnchor = mach_absolute_time(); gPeriods = 0;
        ++gSeed;
    }
    ++gRunning;
    pthread_mutex_unlock(&gLock);
    return 0;
}

static OSStatus stopIO(AudioServerPlugInDriverRef d, AudioObjectID o, UInt32 client)
{
    if (o != kDevice) return kAudioHardwareBadObjectError;
    pthread_mutex_lock(&gLock);
    OSStatus result = gRunning && --gRunning == 0 ? hostClose() : 0;
    pthread_mutex_unlock(&gLock);
    return result;
}

static OSStatus zeroTimeStamp(AudioServerPlugInDriverRef d, AudioObjectID o, UInt32 client, Float64 *sample, UInt64 *host, UInt64 *seed)
{
    pthread_mutex_lock(&gLock);
    if (!gRunning) {
        pthread_mutex_unlock(&gLock);
        return kAudioHardwareNotReadyError;
    }
    gPeriods = (UInt64)((double)(mach_absolute_time() - gAnchor) / gTicksPerPeriod);
    *sample = (Float64)gPeriods * kPeriod; *host = gAnchor + (UInt64)(gPeriods * gTicksPerPeriod); *seed = gSeed;
    pthread_mutex_unlock(&gLock);
    return 0;
}

static OSStatus willDo(AudioServerPlugInDriverRef d, AudioObjectID o, UInt32 client, UInt32 op, Boolean *will, Boolean *inPlace)
{
    *will = op == kAudioServerPlugInIOOperationWriteMix; *inPlace = true;
    return 0;
}

static OSStatus doIO(AudioServerPlugInDriverRef d, AudioObjectID o, AudioObjectID stream, UInt32 client, UInt32 op, UInt32 frames,
                     const AudioServerPlugInIOCycleInfo *cycle, void *main, void *secondary)
{
    if (op != kAudioServerPlugInIOOperationWriteMix) return 0;
    if (o != kDevice || stream != kStream) return kAudioHardwareBadObjectError;
    if (!main || frames > XNU_SOUND_FRAMES) return kAudioHardwareIllegalOperationError;
    if (pthread_mutex_trylock(&gMixLock)) return kAudioHardwareNotReadyError;
    if (!gShared) {
        pthread_mutex_unlock(&gMixLock);
        return kAudioHardwareNotReadyError;
    }
    // Apply the master gain once, at the existing float-to-s16 boundary.
    const float level = atomic_load(&gMuted) ? 0.0f : atomic_load(&gLevel);
    const float *mix = main;
    uint64_t w = atomic_load_explicit(&gShared->written, memory_order_relaxed);
    for (UInt32 i = 0; i < frames; i++) {
        int16_t *to = &gShared->ring[((w + i) % XNU_SOUND_FRAMES) * 2];
        for (int ch = 0; ch < 2; ch++) {
            float sample = mix[i * 2 + ch];
            float v = isfinite(sample) ? sample * level * 32767.0f : 0.0f;
            to[ch] = (int16_t)(v > 32767.0f ? 32767 : v < -32768.0f ? -32768 : lrintf(v));
        }
    }
    atomic_store_explicit(&gShared->written, w + frames, memory_order_release);
    pthread_mutex_unlock(&gMixLock);
    return 0;
}

static OSStatus ioNothing(AudioServerPlugInDriverRef d, AudioObjectID o, UInt32 client, UInt32 op, UInt32 frames,
                          const AudioServerPlugInIOCycleInfo *cycle) { return 0; }

// ---- the driver object
static AudioServerPlugInDriverInterface gInterface, *gInterfacePtr = &gInterface;
static AudioServerPlugInDriverRef gDriver = &gInterfacePtr;

static HRESULT queryInterface(void *d, REFIID iid, LPVOID *out)
{
    CFUUIDRef asked = CFUUIDCreateFromUUIDBytes(NULL, iid);
    const bool ours = CFEqual(asked, IUnknownUUID) || CFEqual(asked, kAudioServerPlugInDriverInterfaceUUID);
    CFRelease(asked);
    if (!ours) { *out = NULL; return E_NOINTERFACE; }
    *out = gDriver; return S_OK;
}
static ULONG refCount(void *d) { return 1; }   // one object for the life of the process
static OSStatus initialize(AudioServerPlugInDriverRef d, AudioServerPlugInHostRef host)
{
    atomic_store(&gHost, host);
    return 0;
}
static OSStatus createDevice(AudioServerPlugInDriverRef d, CFDictionaryRef desc, const AudioServerPlugInClientInfo *c, AudioObjectID *o)
{ return kAudioHardwareUnsupportedOperationError; }
static OSStatus destroyDevice(AudioServerPlugInDriverRef d, AudioObjectID o) { return kAudioHardwareUnsupportedOperationError; }
static OSStatus client(AudioServerPlugInDriverRef d, AudioObjectID o, const AudioServerPlugInClientInfo *c) { return 0; }
static OSStatus configChange(AudioServerPlugInDriverRef d, AudioObjectID o, UInt64 action, void *info) { return 0; }

static AudioServerPlugInDriverInterface gInterface = {
    NULL, queryInterface, refCount, refCount, initialize, createDevice, destroyDevice, client, client, configChange, configChange,
    hasProperty, isSettable, dataSize, getData, setData, startIO, stopIO, zeroTimeStamp, willDo, ioNothing, doIO, ioNothing,
};

void *XnuAudio_Create(CFAllocatorRef allocator, CFUUIDRef type)
{
    return CFEqual(type, kAudioServerPlugInTypeUUID) ? gDriver : NULL;
}
