// SPDX-License-Identifier: GPL-2.0-or-later
// Offline only. A direct test must never reach the desktop decoder.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdlib.h>
#include <stdio.h>
#include <unistd.h>
#include "tu-worker.h"
#ifdef TEST_SELECTION
int main(void) {
    _Static_assert(XR_VERSION == 0x59440004u, "expected paired B13");
    struct xr_ring *r = aligned_alloc(128, sizeof *r);
    assert(r);
    memset(r, 0, sizeof *r);
    xr_ring_init(r, 7);
    struct {
        struct xr_hdr h;
        uint64_t handle, version;
    } open = {{OP_xm2v_device_open, 0, 16, 1}, 1, XR_VERSION};
    assert(!setenv("YUDI_TU_WORKER", "invalid-relative-path", 1));
    assert(xr_ring_write(r, false, &open, sizeof open));
    assert(tu_select(r, NULL) == 0);
    assert(!memcmp(&open, r->bytes[0], sizeof open));
    assert(!atomic_load(&r->lane[0].consumer) && atomic_load(&r->lane[0].producer)==sizeof open);
    open.version = YUDI_TU_VERSION;
    memcpy(r->bytes[0], &open, sizeof open);
    assert(tu_select(r,NULL) < 0);
    open.version++;
    memcpy(r->bytes[0], &open, sizeof open);
    assert(tu_select(r,NULL) < 0);
    atomic_store(&r->lane[0].producer, sizeof open - 1);
    assert(tu_select(r,NULL) < 0);
    xr_ring_stop(r);
    assert(tu_select(r,NULL) < 0);
    free(r);
    puts("B13 worker: normal OPEN intact, invalid worker, bad version, short OPEN and stopped ring refused");
}
#else
#ifndef XR_MAP_TEST
#error test renderer must never be compiled for a device
#endif
void xr_render(struct xr_ring *r, int fd, char **argv) {
    fprintf(stderr,"test entered the wrong renderer\n");
    _exit(2);
}
#endif
