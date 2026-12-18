// SPDX-License-Identifier: GPL-2.0-or-later
#include "xnu-map.h"
#ifdef XR_MAP_TEST
// The Linux harness replaces just the IOKit call. No synthetic address is
// ever returned to a kernel.
extern int xr_test_scalar(uint32_t, uint32_t, const uint64_t *, uint32_t, uint64_t *, uint32_t *);
#define IOConnectCallScalarMethod xr_test_scalar
#else
#include <IOKit/IOKitLib.h>
#endif

bool xr_view_drop(uint32_t connection, struct xr_view *v) {
    if (!connection || !v || !v->token) return false;
    uint64_t id = v->token;
    if (IOConnectCallScalarMethod(connection, 2, &id, 1, NULL, NULL)) return false;
    *v = (struct xr_view){0};
    return true;
}

bool xr_view_map(uint32_t connection, uint64_t bytes, struct xr_view *v) {
    uint64_t in[2] = { XR_ALLOCATE_MAP, xr_map_size(bytes) }, out[2] = {0};
    uint32_t count = 2;
    if (!connection || !v || v->token || !in[1] ||
        IOConnectCallScalarMethod(connection, 1, in, 2, out, &count)) return false;
    struct xr_view result = { (void *)(uintptr_t)out[0], out[1] };
    if (count != 2 || !result.base || !result.token || (out[0] & (XR_MAP_PAGE - 1))) {
        if (result.token) xr_view_drop(connection, &result);
        return false;
    }
    *v = result;
    return true;
}
