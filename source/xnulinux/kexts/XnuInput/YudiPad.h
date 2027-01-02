// SPDX-License-Identifier: BSD-2-Clause-Patent
// The touchpad's fingers as they are, in records of the input channel. One
// write holds a frame: a record for each finger, then the end of it.
#pragma once
#include <stdint.h>
enum {
    YUDI_PAD_TYPE = 0x5952,
    YUDI_PAD_HELLO = 0x4000,    // there is such a touchpad
    YUDI_PAD_END = 0x8000,      // and the button, value: milliseconds
    YUDI_PAD_X = 2880, YUDI_PAD_Y = 1800, // X and Y go this far, Y up
    YUDI_PAD_FINGERS = 8,
};
// code: the finger's number, value: X | Y << 16
