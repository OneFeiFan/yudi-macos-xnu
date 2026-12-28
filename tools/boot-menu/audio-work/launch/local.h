// SPDX-License-Identifier: GPL-3.0-or-later
// Foreground, single-owner API for one explicitly approved session. Compile
// local.c as C. No ALSA or Anland headers are exposed to the C++ UI.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <sys/types.h>
#ifdef __cplusplus
extern "C" {
#endif

enum al_state { AL_UNAVAILABLE, AL_STAGED, AL_STARTING, AL_WAIT_DISPLAY, AL_OFF, AL_PENDING,
                AL_PREPARED, AL_UNPLUGGED, AL_REJECTED, AL_REVOKED };
enum { AL_LIMIT=32 };
struct al_item {
    uint64_t ticket;
    unsigned card, device;
    char label[33];
};
struct al_session;

// Only following a local playback grant. Until the user chooses an item the
// session has no output. This is independent of permission to boot a guest.
struct al_session *al_grant(bool local_playback_consent);
// Call on user request. The returned items are valid until selection,
// refresh, hangup, unplug or revocation. Recheck at confirmation.
int al_list(struct al_session *,struct al_item items[AL_LIMIT]);
int al_choose(struct al_session *,uint64_t ticket);
// Called at the former run boundary after the REC checks + display handoff.
// The caller still owns waitpid, halt and display/input recovery.
pid_t al_start(struct al_session *,bool checked_local_handoff);
// Watch for POLLIN or hangup. Also call al_step on the next deadline.
// -1 means no descriptor or no deadline. Serialized on a single owner.
int al_fd(const struct al_session *);
int al_timeout(const struct al_session *);
enum al_state al_step(struct al_session *);
// Park when possible. Pending selection is cancelled by closing the route.
int al_off(struct al_session *);
// Permanent audio-only revocation. Never sends a signal to the guest.
void al_close(struct al_session *);

#ifdef __cplusplus
}
#endif
