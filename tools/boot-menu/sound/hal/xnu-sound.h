/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * What the hosted system's sound device (XnuAudio.c) and the host's player (xnu-sound-play.c) keep in the memory
 * kexts/XnuShm shares: one ring of the frames the hosted system plays. Both ends are little-endian arm64.
 */
#include <stdatomic.h>
#include <stdint.h>

#define XNU_SOUND_BYTES 65536           /* what XnuShm shares */
#define XNU_SOUND_MAGIC 0x31444e53u     /* "SND1", written by the device once it has the memory */
#define XNU_SOUND_RATE 48000
#define XNU_SOUND_FRAMES 8192           /* stereo s16: 171 ms */

struct xnu_sound {
	_Atomic uint32_t magic;
	uint32_t reserved;
	_Atomic uint64_t written;       /* frames the device has put in the ring, never reset */
	_Atomic uint64_t runs;          /* goes up each time the device starts: the player drops what it had not taken */
	uint8_t pad[4096 - 24];
	int16_t ring[XNU_SOUND_FRAMES * 2];
};
_Static_assert(sizeof(struct xnu_sound) <= XNU_SOUND_BYTES, "the ring fits in what XnuShm shares");
