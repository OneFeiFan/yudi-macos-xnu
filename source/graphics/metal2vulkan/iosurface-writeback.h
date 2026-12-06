#pragma once

#include <stdint.h>

enum class XcmIOSurfaceWriteback {
    Pending,
    Publish,
    Discard,
};

constexpr XcmIOSurfaceWriteback xcmIOSurfaceWritebackAction(
    bool waitSucceeded, bool commandCompleted, bool commandFailed) {
    if (commandFailed) return XcmIOSurfaceWriteback::Discard;
    if (waitSucceeded && commandCompleted) return XcmIOSurfaceWriteback::Publish;
    return XcmIOSurfaceWriteback::Pending;
}

struct XcmColorStoreState {
    uint64_t initial = 0;
    uint64_t final = 0;
    bool transitioned = false;

    void begin(uint64_t action) {
        initial = final = action;
        transitioned = false;
    }

    void update(uint64_t action, bool accepted) {
        if (!accepted) return;
        transitioned = transitioned || final != action;
        final = action;
    }

    bool admitsWriteback(bool ended, uint64_t dontCare) const {
        return ended && final != dontCare;
    }
};
