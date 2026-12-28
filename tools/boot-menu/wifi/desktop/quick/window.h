// SPDX-License-Identifier: MIT
#pragma once
#include "session.h"

// Waiting never binds, posts, or cancels a station request while in the
// background. A preview may be opened only for a ticket seen in front.
static inline int yq_preview(int focused, int location, unsigned count, struct yd_ticket t)
{
    return focused && location && count==1 && yd_live(t);
}

// NSAlert's first (default) button is always Cancel. No keyboard shortcut
// or focus change counts as selecting a network.
static inline int yq_selected(long reply,long cancel,unsigned long count)
{
    if (cancel<=0 || reply<=cancel || (unsigned long)(reply-cancel)>count) return -1;
    return (int)(reply-cancel-1);
}
