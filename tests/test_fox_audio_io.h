// SPDX-License-Identifier: GPL-2.0-only
// Run the patched plug-in callbacks in a separate process. Only IOKit and
// Mach time are test doubles. Never open a device or read an audio file.
#define _GNU_SOURCE
#include <assert.h>
#include <math.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include "xnu-sound.h"

typedef int OSStatus, io_connect_t, kern_return_t, io_service_t;
typedef uint64_t UInt64, mach_vm_address_t, mach_vm_size_t;
typedef uint32_t UInt32, AudioObjectID;
typedef void *AudioServerPlugInDriverRef;
typedef void AudioServerPlugInIOCycleInfo;
typedef double Float64;
typedef struct { UInt32 numer, denom; } mach_timebase_info_data_t;
enum { kAudioHardwareBadObjectError=1, kAudioHardwareIllegalOperationError, kAudioHardwareNotReadyError,
       kAudioHardwareUnspecifiedError, kAudioServerPlugInIOOperationWriteMix,
       kIOReturnNoSpace, kIOReturnNotFound, kIOMapAnywhere, IO_OBJECT_NULL=0, kIOMainPortDefault=0 };
#define os_log_error(...) ((void)0)

enum { NO_DEVICE, DENIED, MAP_ERROR, SHORT_MAP, GOOD } mode;
static unsigned handles, mappings;
static UInt64 now;
static int mach_task_self(void) { return 100; }
static UInt64 mach_absolute_time(void) { return now; }
static void mach_timebase_info(mach_timebase_info_data_t *tb) { tb->numer=125; tb->denom=3; }
static const char *IOServiceMatching(const char *name) {return name;}
static int IOServiceGetMatchingService(int port, const char *name)
{
    assert(!port && !strcmp(name,"XnuShm"));
    return mode == NO_DEVICE ? 0 : 2;
}
static int IOServiceOpen(int device, int task, int type, io_connect_t *out)
{
    assert(device==2 && task==100 && !type && !handles);
    if (mode==DENIED) return -1;
    *out=7;
    ++handles;
    return 0;
}
static void IOObjectRelease(int device) {assert(device==2);}
static int IOServiceClose(int fd) {assert(fd==7 && handles==1 && !mappings); --handles; return 0;}
static int IOConnectMapMemory64(int fd, int type, int task, UInt64 *at, UInt64 *size, int flag)
{
    assert(fd==7 && !type && task==100 && flag==kIOMapAnywhere && !mappings);
    if (mode==MAP_ERROR) return -1;
    *size=XNU_SOUND_BYTES-(mode==SHORT_MAP);
    void *p=mmap(NULL,XNU_SOUND_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,3,0);
    assert(p!=MAP_FAILED);
    *at=(uintptr_t)p;
    ++mappings;
    return 0;
}
static int IOConnectUnmapMemory64(int fd, int type, int task, UInt64 at)
{
    assert(fd==7 && !type && task==100 && mappings==1);
    assert(!munmap((void *)(uintptr_t)at,XNU_SOUND_BYTES));
    --mappings;
    return 0;
}

#include "hal-io.inc"

static int mix(float *p, unsigned n)
{
    return doIO(NULL,kDevice,kStream,12,kAudioServerPlugInIOOperationWriteMix,n,NULL,p,NULL);
}

