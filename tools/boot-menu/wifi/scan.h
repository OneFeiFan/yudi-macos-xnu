// SPDX-License-Identifier: MIT
// REC side only. One active snapshot per operation. Host addresses, network
// names and raw IEs must stay on the tablet. No text commands from the guest.
#ifndef YUDI_WIFI_SCAN_H
#define YUDI_WIFI_SCAN_H
#include <stdint.h>
#include <sys/types.h>
#include <stddef.h>

#include "scan-abi.h"
enum yw_state { YW_ATTACH, YW_START, YW_WAIT, YW_PAGE, YW_DONE, YW_FAIL };
struct yw_scan {
    int fd;
    enum yw_state phase;
    unsigned count, pages, skipped;
    uint32_t next;
    int64_t until_ms;
    struct yw_bss *records;
};
// Caller supplies YW_SCAN_MAX records. Use an existing host event loop:
// poll fd for POLLIN up to until_ms (CLOCK_MONOTONIC), then call step.
// Return 0 pending, 1 complete, negative errno on failure. Publish only
// completed snapshots. Close the socket on cancellation and completion.
int yw_scan_open(struct yw_scan *, struct yw_bss *);
int yw_scan_step(struct yw_scan *);
void yw_scan_close(struct yw_scan *);
pid_t yw_join_open(const struct yw_target *, const char *);
#endif
