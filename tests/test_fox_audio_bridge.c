// SPDX-License-Identifier: GPL-3.0-or-later
// ABI probe only. The production bridge and its one callback slot are unchanged.
// The owner serializes this connection, callback, and manual shutdown.
#define _GNU_SOURCE
#include "anland_device.h"
#include "../tools/boot-native/audio-clock.h"

int bridge_audio_connected(anland_device *dev, struct yas_clock *s)
{
    if (yas_clock_open(s, anland_device_audio_fd(dev))) return -1;
    anland_device_set_pre_release_cb(dev, yas_clock_stop, s);
    return 0;
}

void bridge_audio_close(anland_device *dev, struct yas_clock *s)
{
    anland_device_set_pre_release_cb(dev, NULL, NULL);
    yas_clock_stop(s);
}
