// SPDX-License-Identifier: GPL-3.0
#pragma once
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

// Existing input_in ABI. The kernel only consumes whole eight-byte records.
struct bridge_key_record { uint16_t type, code; int32_t value; };
struct bridge_keyboard {
    bool held[256], pending;
    unsigned count, pad;
};

static inline void bridge_keyboard_fault(struct bridge_keyboard *k, ssize_t written)
{
    // Never retain characters for retry. If a record is incomplete, fill
    // the missing suffix with 0xff before the release marker. A truncated
    // SYN_REPORT thus cannot commit an unconfirmed press on the REC guest.
    if (written>0) k->pad=(k->pad-(unsigned)written)&7u;
    k->pending=true;
}

static inline bool bridge_keyboard_append(struct bridge_keyboard *k, int fd,
                                          const void *data, size_t length)
{
    if (fd<0 || k->pending) return false;
    ssize_t n=write(fd,data,length);
    if (n<0 && errno==EINTR) n=write(fd,data,length);
    if (n==(ssize_t)length) return true;
    bridge_keyboard_fault(k,n);
    return false;
}

// At most one repair attempt per main-loop iteration. A full disk or a
// disconnected writer cannot start an inner retry loop or replay old keys.
static inline void bridge_keyboard_flush(struct bridge_keyboard *k, int fd)
{
    if (!k->pending || fd<0) return;
    const struct bridge_key_record dropped={0,3,0}; // EV_SYN / SYN_DROPPED
    unsigned char packet[7+sizeof dropped];
    memset(packet,0xff,k->pad);
    memcpy(packet+k->pad,&dropped,sizeof dropped);
    size_t size=k->pad+sizeof dropped;
    ssize_t n=write(fd,packet,size);
    if (n!=(ssize_t)size) {
        bridge_keyboard_fault(k,n);
        return;
    }
    memset(k,0,sizeof *k);
}

static inline void bridge_keyboard_start(struct bridge_keyboard *k, int fd)
{
    // A previous writer may have stopped without a final release. Do not
    // truncate or seek the shared log, including after a mid-record exit.
    if (fd<0) return;
    struct stat st;
    k->pending=true;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode)) k->pad=(8u-(unsigned)st.st_size)&7u;
    bridge_keyboard_flush(k,fd);
}

static inline void bridge_keyboard_disconnect(struct bridge_keyboard *k, int fd)
{
    if (!k->count || k->pending) return;
    k->pending=true;
    bridge_keyboard_flush(k,fd);
}

static inline void bridge_keyboard_key(struct bridge_keyboard *k, int fd, unsigned code, bool down)
{
    if (!code || code>=256 || k->held[code]==down) return;
    struct bridge_key_record pair[2]={{1,(uint16_t)code,down ? 1 : 0},{0,0,0}};
    if (!bridge_keyboard_append(k,fd,pair,sizeof pair)) return;
    k->held[code]=down;
    k->count=down ? k->count+1 : k->count-1;
}
