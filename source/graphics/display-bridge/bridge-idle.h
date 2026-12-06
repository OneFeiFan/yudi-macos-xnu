#ifndef YUDI_BRIDGE_IDLE_H
#define YUDI_BRIDGE_IDLE_H

#include <poll.h>

enum {
    BRIDGE_WAIT_MS = 8,
    BRIDGE_IDLE_WAIT_MS = 24,
    BRIDGE_IDLE_GRACE_MS = 500,
    BRIDGE_HEARTBEAT_MS = 1000,
};

static int bridge_probe_timeout(double now, double last_activity, double last_commit)
{
    const int timeout = now - last_activity >= BRIDGE_IDLE_GRACE_MS
                      ? BRIDGE_IDLE_WAIT_MS : BRIDGE_WAIT_MS;
    const double remaining = last_commit + BRIDGE_HEARTBEAT_MS - now;
    if (remaining <= 0)
        return 0;
    if (remaining >= timeout)
        return timeout;
    /* Keep the next heartbeat deadline, allowing for whole poll milliseconds. */
    const int whole = (int)remaining;
    return whole + (remaining > whole);
}

/* Return input readiness only. Target readiness also wakes the caller, but
 * the next transport check owns eventfd consumption and peer recovery. */
static int bridge_poll_work(int input, int target, int timeout)
{
    struct pollfd channels[] = {
        { .fd = input, .events = POLLIN },
        { .fd = target, .events = POLLIN },
    };
    const int ready = poll(channels, 2, timeout);
    if (ready <= 0)
        return ready;
    return (channels[0].revents & POLLIN) &&
           !(channels[0].revents & (POLLHUP | POLLERR | POLLNVAL));
}

#endif
