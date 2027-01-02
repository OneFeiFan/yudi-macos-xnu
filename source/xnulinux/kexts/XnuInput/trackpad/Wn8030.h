// SPDX-License-Identifier: BSD-2-Clause-Patent
// The touchpad report of the keyboard cover's controller: id, buttons, fingers
// of six bytes {flags, id, X, Y}, and how many there are.
#pragma once
#define WN8030_TOUCHPAD_ID 0x19u
#define WN8030_TOUCHPAD_FINGERS 3u
#define WN8030_TOUCHPAD_REPORT (3u + 6u * WN8030_TOUCHPAD_FINGERS)
#define WN8030_GAP_BUCKETS 8u
// Longer without a report, and a finger far away is another one.
#define WN8030_POINTER_GAP_MS 60u
