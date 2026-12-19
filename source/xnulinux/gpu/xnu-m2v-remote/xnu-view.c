// SPDX-License-Identifier: GPL-2.0-or-later
#include "xnu-map.h"
#ifdef XR_MAP_TEST
// The Linux harness replaces the IOKit calls. No synthetic address is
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

static bool map_view(uint32_t connection, uint64_t request, uint64_t size, struct xr_view *v) {
    uint64_t in[2] = { request, size }, out[2] = {0};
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

bool xr_view_map(uint32_t connection, uint64_t bytes, struct xr_view *v) {
    return map_view(connection, XR_ALLOCATE_MAP, xr_map_size(bytes), v);
}

#ifdef XR_RING
#include "ring.h"
bool xr_view_window(uint32_t connection, uint64_t bytes, struct xr_view *v) {
    return map_view(connection, XR_SURFACE_MAP, xr_map_size(bytes), v);
}
#ifdef XR_MAP_TEST
extern uint32_t xr_test_open(void);
extern void xr_test_close(uint32_t);
#define open_session xr_test_open
#define close_session xr_test_close
#else
static uint32_t open_session(void) {
    // Use the same accelerator and user-client type as libxnudrm. No render
    // node, Vulkan loader or guest-side DRM library is involved here.
    io_service_t service = IOServiceGetMatchingService(kIOMainPortDefault,
        IOServiceMatching("XnuCpuMetalAccelerator"));
    if (!service)
        service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("XnuDrm"));
    if (!service) return 0;
    io_connect_t connection = 0;
    kern_return_t kr = IOServiceOpen(service, mach_task_self(), XNUDRM_CONNECT_TYPE, &connection);
    IOObjectRelease(service);
    return kr == KERN_SUCCESS ? connection : 0;
}

static void close_session(uint32_t connection) {
    IOServiceClose(connection);
}
#endif

// The client serializes open/close and stops both stream workers before
// close. A ring and every buffer it references belong to one user client.
static uint32_t session;

uint32_t xr_guest_connection(void) {
    return session;
}

bool xr_guest_open(struct xr_view *ring) {
    if (session || !ring || ring->token || ring->base) return false;
    uint32_t connection = open_session();
    if (!connection) return false;
    if (!map_view(connection, XR_RING_MAP, XR_RING_BYTES, ring)) {
        close_session(connection);
        return false;
    }
    session = connection;
    return true;
}

void xr_guest_close(struct xr_view *ring) {
    if (!session) return;
    if (ring && ring->token) xr_view_drop(session, ring);
    // clientClose also reclaims slots when the explicit UNMAP failed.
    close_session(session);
    session = 0;
    if (ring) *ring = (struct xr_view){0};
}
#endif
