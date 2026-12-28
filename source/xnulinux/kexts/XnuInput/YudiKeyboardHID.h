// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stdint.h>

// REC keyboard reports. Remember only successful HID deliveries. Never
// replay a failed press or queue a sequence of characters across a fault.
struct YudiKeyboardHID {
  bool pendingRelease = false;

  static bool resetRecord(uint16_t code, int32_t value) {
    // EV_SYN/SYN_DROPPED, or the invalid suffix of an incomplete SYN_REPORT.
    return code == 3 || (code == 0 && value < 0);
  }

  template<typename Submit>
  void report(uint8_t &modifiers, uint8_t (&keys)[6], uint8_t (&sent)[8],
              bool reset, Submit submit) {
    if (reset || pendingRelease) {
      modifiers = 0;
      for (auto &key : keys) key = 0;
    }
    uint8_t next[8] = {modifiers, 0};
    for (unsigned i = 0; i < 6; ++i) next[i+2] = keys[i];
    bool changed = pendingRelease;
    for (unsigned i = 0; i < 8; ++i) changed |= next[i] != sent[i];
    if (!changed) return;
    pendingRelease = !submit(next);
    if (pendingRelease) {
      modifiers = 0;
      for (auto &key : keys) key = 0;
      return;
    }
    for (unsigned i = 0; i < 8; ++i) sent[i] = next[i];
  }
};
