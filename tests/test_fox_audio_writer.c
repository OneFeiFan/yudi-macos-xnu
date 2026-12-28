// SPDX-License-Identifier: GPL-2.0-only
// Synthetic upstream process. The test supplies XnuAudio.c's unmodified doIO
// body separately, without linking it into the host or a distributable binary.
#include <assert.h>
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <unistd.h>
#include "xnu-sound.h"

_Static_assert(XNU_SOUND_BYTES == 65536 && XNU_SOUND_MAGIC == 0x31444e53u &&
               XNU_SOUND_RATE == 48000 && XNU_SOUND_FRAMES == 8192, "SND1 constants");
_Static_assert(offsetof(struct xnu_sound, magic) == 0 &&
               offsetof(struct xnu_sound, written) == 8 &&
               offsetof(struct xnu_sound, runs) == 16 &&
               offsetof(struct xnu_sound, ring) == 4096 &&
               sizeof(((struct xnu_sound *)0)->ring) == 8192*4, "SND1 layout");

typedef int32_t OSStatus;
typedef void *AudioServerPlugInDriverRef;
typedef uint32_t AudioObjectID, UInt32;
typedef void AudioServerPlugInIOCycleInfo;
enum { kAudioServerPlugInIOOperationWriteMix = 1 };
static struct xnu_sound *gShared;
#include "doIO.inc"

int main(int argc, char **argv)
{
    assert(argc == 4);
    unsigned start = (unsigned)atoi(argv[1]), n = (unsigned)atoi(argv[2]);
    assert(start + n < 32767);
    gShared = mmap(NULL, XNU_SOUND_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, 3, 0);
    assert(gShared != MAP_FAILED);
    close(3);
    atomic_store(&gShared->magic, XNU_SOUND_MAGIC);
    if (atoi(argv[3])) atomic_fetch_add(&gShared->runs, 1);
    for (unsigned i = 0; i < n;) {
        float mix[512 * 2];
        unsigned count = n-i > 512 ? 512 : n-i;
        for (unsigned j = 0; j < count; ++j) {
            float x = (float)(start+i+j)/32767.0f;
            mix[j*2] = x;
            mix[j*2+1] = -x;
        }
        assert(!doIO(NULL, 0, 0, 0, kAudioServerPlugInIOOperationWriteMix,
                     count, NULL, mix, NULL));
        i += count;
    }
    assert(!munmap(gShared, XNU_SOUND_BYTES));
    return 0;
}
