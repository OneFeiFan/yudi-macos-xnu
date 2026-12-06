/*
 * Turnip's Darwin backend over the guest's virtio GPU (tu_knl_darwin_virtgpu.cc): the NativeAdreno ABI methods tu_knl_darwin.cc
 * calls, served by a DRM native context (NativeAdreno's virtgpu methods) in the msm protocol of the host's drm2kgsl.
 * SPDX-License-Identifier: MIT
 */
#ifndef TU_KNL_DARWIN_VIRTGPU_H
#define TU_KNL_DARWIN_VIRTGPU_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <mach/mach.h>

/* TU_DARWIN_VIRTGPU=1 */
bool dwv_enabled(void);
bool dwv_uses_xnudrm(void);
bool dwv_native_bo_enabled(void);
bool dwv_native_bo_gpu_read_only_enabled(void);
bool dwv_bo_uses_native_va(uint64_t handle);
/* The DRM context, its msm shmem and its submit queue; closing the connection ends them all. */
kern_return_t dwv_open(void);
uint32_t dwv_priorities(void);
kern_return_t dwv_set_priority(uint32_t priority);
kern_return_t dwv_set_deadline(void);
void dwv_close(void);
/* Requested BO access within this driver. Only BoMap consumes it. */
enum class dwv_bo_access {
   ordinary,
   native_read_only,
   private_commands,
};

/* A retryable allocation may report pressure with the transport lock released. */
struct dwv_pressure_observer {
   void (*notify)(void *context, uint32_t epoch);
   void *context;
};

/* One NativeAdreno ABI method, as dw_call would make it. */
kern_return_t dwv_call(uint32_t method, const void *in, size_t in_size, void *out, size_t out_size,
                      uint32_t *pressure_epoch = nullptr,
                      dwv_bo_access access = dwv_bo_access::ordinary,
                      const dwv_pressure_observer *observer = nullptr);
/* A BO's CPU view: its guest pages mapped into this task (it lasts until BoFree). */
kern_return_t dwv_map(uint64_t handle, void **address, uint64_t *bytes);
/* Publish static command words via the host-owned native BO. On success each
 * upload was acknowledged. The caller must own the BO and exclude any
 * in-flight reads of the affected bytes until it finishes the publication. */
__attribute__((visibility("hidden")))
kern_return_t dwv_publish_command_bytes(uint64_t handle, uint64_t offset,
                                        const void *bytes, size_t size);

#endif
