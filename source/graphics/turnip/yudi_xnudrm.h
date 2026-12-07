/* SPDX-License-Identifier: MIT */
#ifndef YUDI_XNUDRM_H
#define YUDI_XNUDRM_H

#include <mach/kern_return.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct yudi_xnudrm;

/* Internal CREATE_BLOB output. The pressure epoch travels in the host reply's pad. */
struct yudi_xnudrm_create_blob_reply {
    uint32_t handle, resource_id, pressure_epoch;
};
kern_return_t yudi_xnudrm_open(struct yudi_xnudrm **connection);
void yudi_xnudrm_close(struct yudi_xnudrm *drm);
kern_return_t yudi_xnudrm_call(struct yudi_xnudrm *drm, uint32_t op,
                              const void *in, size_t in_size, void *out, size_t out_size);

#ifdef __cplusplus
}
#endif

#endif
