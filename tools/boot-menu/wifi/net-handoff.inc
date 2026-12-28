// SPDX-License-Identifier: MIT
// Embedded in the one real netdev owner. No global flag and no extra worker.
// The original TX lock serializes all transitions and raw Wi-Fi operations.
// Poll dispatch does not hold it across inputPacket (which can re-enter TX).
#include "net-handoff.h"
#include "wifi-interface.h"
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include <linux64/linux64.h>
#endif

class YwNetRoute {
    IOLock *lock = nullptr; // owned by XnuEthernet
    unsigned char *rx = nullptr; // same scratch as the sole polling worker
    UInt64 serial = 0, borrower = 0, until = 0, duration = 0;
    bool polling = false, closed = false;
    unsigned pending = 0, drain = 0;
    // Both reviewed fki_main.c and fki_mod.c cap the one xnu0 FIFO here.
    static constexpr unsigned maxQueued = 1024;
    // The counter limits each worker pass, not the lifetime of the lock.
    // Drain through an empty read, never give a prior owner's frame to en0.
    static constexpr unsigned perPass = 16;

    long boundaryRead(unsigned char *destination = nullptr)
    {
        // The normal helper folds every negative result into zero. Only
        // an explicit empty 817 reply establishes an ownership boundary.
        static_assert(LINUX64_CALL_NET_RECV == 817, "unexpected FKI receive call");
        if (!linux64_hook) return -1;
        linux64_buf_req q = {destination ? destination : rx, YW_FRAME_BYTES, -1};
        linux64_call(LINUX64_CALL_NET_RECV, &q);
        return q.result;
    }
    void restore()
    {
        borrower = until = 0;
        drain = maxQueued;
    }
    void expire(UInt64 now)
    {
        if (borrower && now >= until) restore();
    }
    IOReturn accept(yw_route op, UInt64 &token, unsigned char *frame, unsigned *bytes)
    {
        UInt64 now = mach_continuous_time();
        expire(now);
        if (closed) return kIOReturnNotReady;
        if (op == yw_route::borrow) {
            if (token || !duration || now + duration <= now) return kIOReturnBadArgument;
            if (polling || borrower || pending || drain) return kIOReturnBusy;
            // No rx-count API. Stage exactly one old frame in en0's own
            // buffer for its next poll. Never steal or discard it to switch.
            long n = boundaryRead();
            if (n < 0 || n > YW_FRAME_BYTES) return kIOReturnError;
            if (n) {
                pending = static_cast<unsigned>(n);
                return kIOReturnBusy;
            }
            if (!++serial) ++serial;
            token = borrower = serial;
            until = now + duration;
            return kIOReturnSuccess;
        }
        if (!token || token != borrower) return kIOReturnNotReady;
        if (op == yw_route::giveBack) {
            restore();
            token = 0;
            return kIOReturnSuccess;
        }
        if (op == yw_route::renew) {
            if (now + duration <= now) return kIOReturnError;
            until = now + duration;
            return kIOReturnSuccess;
        }
        if (!frame || !bytes) return kIOReturnBadArgument;
        if (op == yw_route::send) {
            if (*bytes < 14 || *bytes > YW_FRAME_BYTES) return kIOReturnBadArgument;
            return linux64_net_send(frame, *bytes) == static_cast<long>(*bytes)
                ? kIOReturnSuccess : kIOReturnError;
        }
        if (op != yw_route::receive || *bytes < YW_FRAME_BYTES) return kIOReturnBadArgument;
#ifdef YUDI_WIFI_SKYWALK
        // A dead REC transport must not keep renewing an empty connection.
        long n = boundaryRead(frame);
#else
        long n = linux64_net_recv(frame, YW_FRAME_BYTES);
#endif
        if (!n) return kIOReturnNotReady;
        if (n < 14 || n > YW_FRAME_BYTES) {
            __builtin_memset(frame, 0, YW_FRAME_BYTES);
            return kIOReturnError;
        }
        *bytes = static_cast<unsigned>(n);
        return kIOReturnSuccess;
    }

public:
    void init(IOLock *mutex, unsigned char *buffer)
    {
        lock = mutex;
        rx = buffer;
        clock_interval_to_absolutetime_interval(1, kSecondScale, &duration);
    }
    // No wait for the networking family from inside a station gate.
    IOReturn request(yw_route op, UInt64 &token, unsigned char *frame, unsigned *bytes)
    {
        if (!lock || !IOLockTryLock(lock)) return kIOReturnBusy;
        IOReturn status = accept(op, token, frame, bytes);
        IOLockUnlock(lock);
        return status;
    }
    // Called under fTxLock by the original mbuf output routine.
    long ethernetSend(const void *p, unsigned long n)
    {
        expire(mach_continuous_time());
        return closed || drain || borrower ? 0 : linux64_net_send(p, n);
    }
    // The original worker exclusively owns rx between beginPoll and endPoll.
    bool beginPoll(bool &stop)
    {
        IOLockLock(lock);
        expire(mach_continuous_time());
        stop = closed;
        bool run = !closed && !polling && !borrower;
        if (run) polling = true;
        IOLockUnlock(lock);
        return run;
    }
    long ethernetRead()
    {
        if (pending) {
            long n = pending;
            pending = 0;
            return n;
        }
        return linux64_net_recv(rx, YW_FRAME_BYTES);
    }
    bool reclaim()
    {
        // Called only with the poll reservation. Never feed drained traffic
        // into the other ifnet. Retry on the next poll after bounded work.
        IOLockLock(lock);
        bool returning = drain != 0;
        if (returning) {
            for (unsigned n = 0; n < perPass; ++n) {
                long count = boundaryRead();
                if (count < 0) break;
                if (!count || !--drain) { drain = 0; break; }
            }
        }
        IOLockUnlock(lock);
        return returning;
    }
    void endPoll()
    {
        IOLockLock(lock);
        polling = false;
        IOLockUnlock(lock);
    }
    void close()
    {
        if (!lock) return;
        IOLockLock(lock);
        closed = true;
        borrower = 0;
        IOLockUnlock(lock);
    }
};
