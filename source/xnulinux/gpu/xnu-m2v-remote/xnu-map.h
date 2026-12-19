// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef YUDI_M2V_XNU_MAP_H
#define YUDI_M2V_XNU_MAP_H
#include <stdint.h>
#include <stddef.h>
#include <stdbool.h>
#include "../xnu-drm/xnudrm_proto.h"

// A MAP request with a zero GEM handle (refused by the original daemon).
// There is no address, fd, or caller-chosen owner in the allocation request.
#define XR_ALLOCATE_MAP UINT64_C(0x594d325600000000)
#define XR_RING_MAP UINT64_C(0x594d325700000000)
#define XR_RING_BYTES (33u * 16384u)
#define XR_MAP_PAGE 16384u
#define XR_MAP_MAX (64u << 20)  // yudi_dma16 MAX_BUFFER
static inline size_t xr_map_size(uint64_t bytes) {
    if (!bytes || bytes > XR_MAP_MAX) return 0;
    return (bytes + XR_MAP_PAGE - 1) & ~(uint64_t)(XR_MAP_PAGE - 1);
}

// Exclude private/managed storage, unknown option bits and oversize buffers
// before allocation. A refused MAP is never retried as a different resource.
static inline bool xr_map_eligible(uint64_t bytes, uint64_t opts) {
    return opts == 0 && xr_map_size(bytes) != 0;
}

// One dedicated session per XnuDrm user client. The owner is taken from
// OPEN by the dispatcher, never from the M2V command stream. The dispatcher
// serializes MAP/UNMAP/CLOSE. Binding and GPU retirement run independently.
// Pass a borrowed system heap only after OPEN confirmed XNUDRM_OPEN_ALIAS_16K.
// A negative descriptor preserves the strict DMA16 contract.
struct xr_maps;
struct xr_maps *xr_maps_open(uint32_t owner, int dma16, int system_heap, int hostcall);
int xr_maps_dispatch(struct xr_maps *, struct xnudrm_hdr *, struct xnudrm_range *, size_t capacity);
void xr_maps_close(struct xr_maps *); // after guest slot teardown and command worker join
struct Xm2vDevice;
struct Xm2vBuffer;
struct Xm2vBuffer *xr_maps_bind(struct xr_maps *, struct Xm2vDevice *, uint64_t token,
                                uint64_t bytes, void **base);

// Guest side. The connection belongs to the same session as the command stream.
struct xr_view { void *base; uint64_t token; };
bool xr_view_map(uint32_t connection, uint64_t bytes, struct xr_view *);
bool xr_view_drop(uint32_t connection, struct xr_view *);
#ifdef XR_RING
bool xr_view_window(uint32_t connection, uint64_t bytes, struct xr_view *);
struct backing;
void xr_maps_retired(struct xr_maps *, uint64_t token);
void xr_release_window(struct backing *, int grants);
bool xr_guest_open(struct xr_view *ring);
uint32_t xr_guest_connection(void);
void xr_guest_close(struct xr_view *ring);
struct xr_ring *xr_maps_ring(struct xr_maps *);
int xr_maps_ring_fd(struct xr_maps *); // borrowed, valid through xr_maps_close
int xr_maps_take_fd(struct xr_maps *, uint64_t token, uint64_t bytes);
struct Xm2vBuffer *xr_bind_file(int fd, struct Xm2vDevice *, uint64_t token, uint64_t bytes, void **base, struct backing **);
#endif
#endif
