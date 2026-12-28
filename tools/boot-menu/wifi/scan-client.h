// SPDX-License-Identifier: MIT
// Workloop-side scan iterator. Allocate outside the kernel stack. Only
// consume record while next returns READY and count is nonzero. Stop on
// completion, timeout, abort and interface teardown. Retry BUSY on a timer.
#ifndef YUDI_WIFI_CLIENT
#define YUDI_WIFI_CLIENT
#include "scan-abi.h"
struct yw_client {
    struct yw_query request;
    unsigned int active, next, total;
};
#ifdef __cplusplus
extern "C" {
#endif
// No iterator, no wait. READY includes a disabled interface (flags=0).
// ASSOC means WPA_COMPLETED, not an IP lease. All non-READY results clear
// out. Treat BUSY as transient, STALE as unknown, ERROR as unsupported.
unsigned yudi_wifi_radio(struct yw_radio *out);
// R2 alone may supply the current interface identity. The ordinary scan
// and R1 state interfaces remain available when R2 is absent.
unsigned yudi_wifi_station(struct yw_station *station, struct yw_radio *radio);
static inline unsigned yw_bound_radio(const struct yw_station *bound, struct yw_radio *radio)
{
    struct yw_station current_station;
    unsigned result = yudi_wifi_station(&current_station, radio);
    if (result != YW_READY) return result;
    if (yw_same_station(bound, &current_station)) return YW_READY;
    __builtin_memset(radio, 0, sizeof *radio);
    return YW_STALE;
}
unsigned yudi_wifi_query(struct yw_query *, unsigned, unsigned);
unsigned yudi_wifi_begin(struct yw_client *);
unsigned yudi_wifi_join(struct yw_client *, const struct yw_target *);
unsigned yudi_wifi_next(struct yw_client *);
unsigned yudi_wifi_stop(struct yw_client *);
#ifdef __cplusplus
}
#endif
#endif
