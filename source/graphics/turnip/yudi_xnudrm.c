/* SPDX-License-Identifier: MIT */
#include "yudi_xnudrm.h"
#include "yudi_xnudrm_proto.h"
#include "DroidVMVirtgpuABI.h"
#include "drm-uapi/drm.h"
#include "drm-uapi/virtgpu_drm.h"

#include <IOKit/IOKitLib.h>
#include <pthread.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { CAPSET_DRM = 6, MAX_RINGS = 64, IOCTL_PAYLOAD_BYTES = DROIDVM_VIRTGPU_MAX_COMMAND + 256 };

struct mapped_blob {
    struct mapped_blob *next;
    uint64_t size, address, map_id;
    uint32_t handle, res_id;
};

struct submitted_fence {
    struct submitted_fence *next;
    uint64_t serial;
    uint32_t host_id, ring;
};

struct yudi_xnudrm {
    io_connect_t conn;
    pthread_mutex_t lock;
    struct mapped_blob *blobs;
    struct submitted_fence *fences;
    uint64_t next_serial;
    uint64_t completed[MAX_RINGS];
    struct xnudrm_hdr header;
    unsigned char payload[IOCTL_PAYLOAD_BYTES];
};

_Static_assert(offsetof(struct yudi_xnudrm, payload) == offsetof(struct yudi_xnudrm, header) +
               sizeof(struct xnudrm_hdr), "hostcall header and payload must be contiguous");

static kern_return_t exchange(struct yudi_xnudrm *drm, uint32_t op, uint64_t arg0,
                              size_t bytes, int32_t *status)
{
    if (bytes > sizeof(drm->payload))
        return kIOReturnNoSpace;
    drm->header = (struct xnudrm_hdr){
        .magic = XNUDRM_MAGIC, .op = op, .arg0 = arg0, .payload_len = (uint32_t)bytes,
    };
    const uint64_t scalars[] = {
        (uintptr_t)&drm->header, sizeof(drm->header) + bytes, (uintptr_t)&drm->header,
        sizeof(drm->header) + sizeof(drm->payload),
    };
    uint64_t size = 0;
    uint32_t count = 1;
    kern_return_t kr = IOConnectCallScalarMethod(drm->conn, 0, scalars, 4, &size, &count);
    if (kr != KERN_SUCCESS)
        return kr;
    if (count != 1 || size < sizeof(drm->header) || size > scalars[3] ||
        drm->header.magic != XNUDRM_MAGIC || drm->header.op != op ||
        drm->header.payload_len != size - sizeof(drm->header))
        return kIOReturnIOError;
    *status = drm->header.status;
    return KERN_SUCCESS;
}

static kern_return_t host_ioctl_pressure(struct yudi_xnudrm *drm, uint32_t number,
                                         size_t size, uint32_t *pressure_epoch)
{
    int32_t status = 0;
    kern_return_t kr = exchange(drm, XNUDRM_IOCTL, number, size, &status);
    if (kr != KERN_SUCCESS)
        return kr;

    if (status == -XNUDRM_ENOMEM) {
        if (pressure_epoch && drm->header.payload_len == size)
            *pressure_epoch = drm->header.pad & UINT32_C(0x7fffffff);
        return kIOReturnNoMemory;
    }
    if (status == -XNUDRM_EAGAIN && number == DRM_COMMAND_BASE + DRM_VIRTGPU_RESOURCE_CREATE_BLOB &&
        drm->header.payload_len == size) {
        if (pressure_epoch)
            *pressure_epoch = drm->header.pad & UINT32_C(0x7fffffff);
        return kIOReturnBusy;
    }
    if (status || drm->header.payload_len != size)
        return kIOReturnIOError;

    if (pressure_epoch)
        *pressure_epoch = drm->header.pad & UINT32_C(0x7fffffff);
    return KERN_SUCCESS;
}

static kern_return_t host_ioctl(struct yudi_xnudrm *drm, uint32_t number, size_t size)
{
    return host_ioctl_pressure(drm, number, size, NULL);
}

static kern_return_t get_param(struct yudi_xnudrm *drm, uint64_t param, uint64_t *value)
{
    if (param == DROIDVM_VIRTGPU_PARAM_ABI_VERSION ||
        param == DROIDVM_VIRTGPU_PARAM_DEFAULT_3D ||
        param == DROIDVM_VIRTGPU_PARAM_CREATE_GUEST_HANDLE) {
        *value = param == DROIDVM_VIRTGPU_PARAM_ABI_VERSION ? DROIDVM_VIRTGPU_ABI_VERSION : 0;
        return KERN_SUCCESS;
    }

    struct drm_virtgpu_getparam args = { .param = param, .value = sizeof(args) };
    memcpy(drm->payload, &args, sizeof(args));
    memset(drm->payload + sizeof(args), 0, sizeof(*value));
    kern_return_t kr = host_ioctl(drm, DRM_COMMAND_BASE + DRM_VIRTGPU_GETPARAM,
                                  sizeof(args) + sizeof(*value));
    if (kr == KERN_SUCCESS)
        memcpy(value, drm->payload + sizeof(args), sizeof(*value));
    return kr;
}

kern_return_t yudi_xnudrm_open(struct yudi_xnudrm **connection)
{
    *connection = NULL;
    io_service_t service = IOServiceGetMatchingService(kIOMainPortDefault,
        IOServiceMatching("XnuCpuMetalAccelerator"));
    if (!service)
        service = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("XnuDrm"));
    if (!service)
        return kIOReturnNotFound;

    struct yudi_xnudrm *drm = calloc(1, sizeof(*drm));
    if (!drm) {
        IOObjectRelease(service);
        return kIOReturnNoMemory;
    }

    if (pthread_mutex_init(&drm->lock, NULL) != 0) {
        IOObjectRelease(service);
        free(drm);
        return kIOReturnNoResources;
    }

    kern_return_t kr = IOServiceOpen(service, mach_task_self(), XNUDRM_CONNECT_TYPE, &drm->conn);
    IOObjectRelease(service);
    if (kr == KERN_SUCCESS) {
        uint64_t mask = 0;
        kr = get_param(drm, DROIDVM_VIRTGPU_PARAM_SUPPORTED_CAPSET_IDS, &mask);
        if (kr == KERN_SUCCESS && !(mask & (UINT64_C(1) << CAPSET_DRM)))
            kr = kIOReturnUnsupported;
    }
    if (kr != KERN_SUCCESS) {
        yudi_xnudrm_close(drm);
        return kr;
    }
    *connection = drm;
    return KERN_SUCCESS;
}

void yudi_xnudrm_close(struct yudi_xnudrm *drm)
{
    if (!drm)
        return;
    if (drm->conn)
        IOServiceClose(drm->conn);

    while (drm->blobs) {
        struct mapped_blob *blob = drm->blobs;
        drm->blobs = blob->next;
        free(blob);
    }
    while (drm->fences) {
        struct submitted_fence *fence = drm->fences;
        drm->fences = fence->next;
        free(fence);
    }
    pthread_mutex_destroy(&drm->lock);
    free(drm);
}

static kern_return_t get_caps(struct yudi_xnudrm *drm, const struct droidvm_virtgpu_get_caps *in,
                              void *out, size_t size)
{
    struct drm_virtgpu_get_caps args = { .cap_set_id = in->capset_id, .cap_set_ver = in->version,
                                        .addr = sizeof(args), .size = (uint32_t)size };
    if (in->capset_id != CAPSET_DRM || !size || size > sizeof(drm->payload) - sizeof(args))
        return kIOReturnBadArgument;
    memcpy(drm->payload, &args, sizeof(args));
    memset(drm->payload + sizeof(args), 0, size);
    kern_return_t kr = host_ioctl(drm, DRM_COMMAND_BASE + DRM_VIRTGPU_GET_CAPS, sizeof(args) + size);
    if (kr == KERN_SUCCESS)
        memcpy(out, drm->payload + sizeof(args), size);
    return kr;
}

static kern_return_t context_init(struct yudi_xnudrm *drm,
                                  const struct droidvm_virtgpu_context_init *in,
                                  struct droidvm_virtgpu_context_init_reply *out)
{
    const struct drm_virtgpu_context_set_param params[] = {
        { VIRTGPU_CONTEXT_PARAM_CAPSET_ID, in->capset_id },
        { VIRTGPU_CONTEXT_PARAM_NUM_RINGS, in->num_rings },
    };
    const struct drm_virtgpu_context_init args = { .num_params = 2, .ctx_set_params = sizeof(args) };
    if (in->capset_id != CAPSET_DRM || !in->num_rings || in->num_rings > MAX_RINGS)
        return kIOReturnBadArgument;

    memcpy(drm->payload, &args, sizeof(args));
    memcpy(drm->payload + sizeof(args), params, sizeof(params));
    kern_return_t kr = host_ioctl(drm, DRM_COMMAND_BASE + DRM_VIRTGPU_CONTEXT_INIT,
                                  sizeof(args) + sizeof(params));
    if (kr == KERN_SUCCESS)
        *out = (struct droidvm_virtgpu_context_init_reply){ .context_id = drm->header.client };
    return kr;
}

static kern_return_t create_blob(struct yudi_xnudrm *drm, const void *request, size_t size,
                                 struct droidvm_virtgpu_create_blob_reply *out,
                                 uint32_t *pressure_epoch)
{
    struct droidvm_virtgpu_create_blob in;
    if (pressure_epoch)
        *pressure_epoch = 0;
    if (size < sizeof(in))
        return kIOReturnBadArgument;
    memcpy(&in, request, sizeof(in));

    if (in.blob_mem != DROIDVM_VIRTGPU_BLOB_MEM_HOST3D || !in.size || (in.size & 4095) ||
        (in.cmd_size & 3) || in.cmd_size > DROIDVM_VIRTGPU_MAX_COMMAND ||
        in.cmd_size != size - sizeof(in))
        return kIOReturnBadArgument;

    struct mapped_blob *blob = calloc(1, sizeof(*blob));
    if (!blob)
        return kIOReturnNoMemory;

    struct drm_virtgpu_resource_create_blob args = {
        .blob_mem = in.blob_mem, .blob_flags = in.blob_flags, .size = in.size,
        .cmd_size = in.cmd_size, .cmd = in.cmd_size ? sizeof(args) : 0, .blob_id = in.blob_id,
    };
    memcpy(drm->payload, &args, sizeof(args));
    memcpy(drm->payload + sizeof(args), (const unsigned char *)request + sizeof(in), in.cmd_size);
    kern_return_t kr = host_ioctl_pressure(drm, DRM_COMMAND_BASE + DRM_VIRTGPU_RESOURCE_CREATE_BLOB,
                                           sizeof(args) + in.cmd_size, pressure_epoch);
    if (kr != KERN_SUCCESS) {
        free(blob);
        return kr;
    }

    memcpy(&args, drm->payload, sizeof(args));
    blob->handle = args.bo_handle;
    blob->res_id = args.res_handle;
    blob->size = in.size;
    blob->next = drm->blobs;
    drm->blobs = blob;
    *out = (struct droidvm_virtgpu_create_blob_reply){ blob->handle, blob->res_id };
    return KERN_SUCCESS;
}

static kern_return_t resource_call(struct yudi_xnudrm *drm, uint32_t op, uint32_t handle,
                                   void *out)
{
    struct mapped_blob **link = &drm->blobs;
    while (*link && (*link)->handle != handle)
        link = &(*link)->next;
    struct mapped_blob *blob = *link;
    if (!blob)
        return kIOReturnNotFound;

    if (op == DROIDVM_VIRTGPU_RESOURCE_INFO) {
        *(struct droidvm_virtgpu_resource_info_reply *)out =
            (struct droidvm_virtgpu_resource_info_reply){ .resource_id = blob->res_id, .size = blob->size };
        return KERN_SUCCESS;
    }

    if (op == DROIDVM_VIRTGPU_MAP) {
        if (!blob->map_id) {
            const uint64_t in[] = { handle, blob->size };
            uint64_t reply[2] = {0};
            uint32_t count = 2;
            kern_return_t kr = IOConnectCallScalarMethod(drm->conn, 1, in, 2, reply, &count);
            if (kr != KERN_SUCCESS)
                return kr;
            if (count != 2 || !reply[0] || !reply[1])
                return kIOReturnIOError;
            blob->address = reply[0];
            blob->map_id = reply[1];
        }
        *(struct droidvm_virtgpu_map_reply *)out =
            (struct droidvm_virtgpu_map_reply){ blob->address, blob->size };
        return KERN_SUCCESS;
    }

    if (blob->map_id) {
        kern_return_t kr = IOConnectCallScalarMethod(drm->conn, 2, &blob->map_id, 1, NULL, NULL);
        if (kr != KERN_SUCCESS)
            return kr;
        blob->address = blob->map_id = 0;
    }

    const struct drm_gem_close args = { .handle = handle };
    memcpy(drm->payload, &args, sizeof(args));
    kern_return_t kr = host_ioctl(drm, 0x09, sizeof(args));
    if (kr == KERN_SUCCESS) {
        *link = blob->next;
        free(blob);
    }
    return kr;
}

static kern_return_t submit(struct yudi_xnudrm *drm, const void *request, size_t size,
                             struct droidvm_virtgpu_execbuffer_reply *out)
{
    struct droidvm_virtgpu_execbuffer in;
    if (size < sizeof(in))
        return kIOReturnBadArgument;
    memcpy(&in, request, sizeof(in));
    if (!in.size || (in.size & 3) || in.size != size - sizeof(in) ||
        in.size > DROIDVM_VIRTGPU_MAX_COMMAND || in.ring_idx >= MAX_RINGS ||
        (in.flags & ~DROIDVM_VIRTGPU_EXEC_FENCE))
        return kIOReturnBadArgument;

    const bool notify = (in.flags & DROIDVM_VIRTGPU_EXEC_FENCE) != 0;
    struct submitted_fence *fence = notify ? calloc(1, sizeof(*fence)) : NULL;
    if (notify && !fence)
        return kIOReturnNoMemory;
    struct drm_virtgpu_execbuffer args = {
        .flags = notify ? VIRTGPU_EXECBUF_FENCE_FD_OUT | VIRTGPU_EXECBUF_RING_IDX : 0,
        .size = in.size, .command = sizeof(args), .fence_fd = -1, .ring_idx = in.ring_idx,
    };
    memcpy(drm->payload, &args, sizeof(args));
    memcpy(drm->payload + sizeof(args), (const unsigned char *)request + sizeof(in), in.size);
    kern_return_t kr = host_ioctl(drm, DRM_COMMAND_BASE + DRM_VIRTGPU_EXECBUFFER, sizeof(args) + in.size);
    if (kr != KERN_SUCCESS) {
        free(fence);
        return kr;
    }

    out->fence = 0;
    if (fence) {
        memcpy(&args, drm->payload, sizeof(args));
        if (args.fence_fd <= 0) {
            free(fence);
            return kIOReturnIOError;
        }
        fence->host_id = (uint32_t)args.fence_fd;
        fence->serial = ++drm->next_serial;
        fence->ring = in.ring_idx;
        fence->next = drm->fences;
        drm->fences = fence;
        out->fence = fence->serial;
    }
    return KERN_SUCCESS;
}

/* The caller holds the lock only while polling and retiring handles. */
static kern_return_t poll_fence(struct yudi_xnudrm *drm, const struct droidvm_virtgpu_wait_fence *in)
{
    if (in->fence <= drm->completed[in->ring_idx])
        return KERN_SUCCESS;

    struct submitted_fence *fence = drm->fences;
    while (fence && (fence->serial != in->fence || fence->ring != in->ring_idx))
        fence = fence->next;
    if (!fence)
        return kIOReturnNotFound;

    int32_t status = 0;
    kern_return_t kr = exchange(drm, XNUDRM_FENCE_WAIT, fence->host_id, 0, &status);
    if (kr != KERN_SUCCESS)
        return kr;
    if (status)
        return status == -XNUDRM_ETIME ? kIOReturnBusy : kIOReturnIOError;

    struct submitted_fence **link = &drm->fences;
    while (*link) {
        struct submitted_fence *done = *link;
        if (done->ring != in->ring_idx || done->serial > in->fence) {
            link = &done->next;
            continue;
        }

        kr = exchange(drm, XNUDRM_FENCE_CLOSE, done->host_id, 0, &status);
        if (kr != KERN_SUCCESS)
            return kr;
        if (status)
            return kIOReturnIOError;
        *link = done->next;
        free(done);
    }
    drm->completed[in->ring_idx] = in->fence;
    return KERN_SUCCESS;
}

static kern_return_t wait_fence(struct yudi_xnudrm *drm, const struct droidvm_virtgpu_wait_fence *in)
{
    if (in->ring_idx >= MAX_RINGS)
        return kIOReturnBadArgument;

    const uint64_t start = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    uint64_t delay = 100000;
    for (;;) {
        pthread_mutex_lock(&drm->lock);
        kern_return_t kr = poll_fence(drm, in);
        pthread_mutex_unlock(&drm->lock);
        if (kr != kIOReturnBusy)
            return kr;

        const uint64_t elapsed = clock_gettime_nsec_np(CLOCK_MONOTONIC) - start;
        if (elapsed >= in->timeout_ns)
            return kIOReturnTimeout;
        const uint64_t remaining = in->timeout_ns - elapsed;
        const struct timespec nap = { .tv_nsec = (long)(delay < remaining ? delay : remaining) };
        nanosleep(&nap, NULL);
        if (delay < 2000000)
            delay = delay * 2 < 2000000 ? delay * 2 : 2000000;
    }
}

static kern_return_t call_locked(struct yudi_xnudrm *drm, uint32_t op,
                                 const void *in, size_t in_size, void *out, size_t out_size)
{
    switch (op) {
    case DROIDVM_VIRTGPU_GETPARAM:
        if (in_size == sizeof(struct droidvm_virtgpu_getparam) &&
            out_size == sizeof(struct droidvm_virtgpu_getparam_reply)) {
            struct droidvm_virtgpu_getparam args;
            memcpy(&args, in, sizeof(args));
            return get_param(drm, args.param, &((struct droidvm_virtgpu_getparam_reply *)out)->value);
        }
        break;
    case DROIDVM_VIRTGPU_GET_CAPS:
        if (in_size == sizeof(struct droidvm_virtgpu_get_caps)) {
            struct droidvm_virtgpu_get_caps args;
            memcpy(&args, in, sizeof(args));
            return get_caps(drm, &args, out, out_size);
        }
        break;
    case DROIDVM_VIRTGPU_CONTEXT_INIT:
        if (in_size == sizeof(struct droidvm_virtgpu_context_init) &&
            out_size == sizeof(struct droidvm_virtgpu_context_init_reply)) {
            struct droidvm_virtgpu_context_init args;
            memcpy(&args, in, sizeof(args));
            return context_init(drm, &args, out);
        }
        break;
    case DROIDVM_VIRTGPU_CREATE_BLOB:
        if (out_size == sizeof(struct droidvm_virtgpu_create_blob_reply))
            return create_blob(drm, in, in_size, out, NULL);
        if (out_size == sizeof(struct yudi_xnudrm_create_blob_reply)) {
            struct yudi_xnudrm_create_blob_reply *reply = out;
            struct droidvm_virtgpu_create_blob_reply blob;
            kern_return_t kr = create_blob(drm, in, in_size, &blob, &reply->pressure_epoch);
            if (kr == KERN_SUCCESS) {
                reply->handle = blob.handle;
                reply->resource_id = blob.resource_id;
            }
            return kr;
        }
        break;
    case DROIDVM_VIRTGPU_MAP:
    case DROIDVM_VIRTGPU_RESOURCE_INFO:
    case DROIDVM_VIRTGPU_GEM_CLOSE: {
        size_t expected = op == DROIDVM_VIRTGPU_MAP ? sizeof(struct droidvm_virtgpu_map_reply) :
                          op == DROIDVM_VIRTGPU_RESOURCE_INFO ? sizeof(struct droidvm_virtgpu_resource_info_reply) : 0;
        if (in_size == sizeof(struct droidvm_virtgpu_handle) && out_size == expected) {
            struct droidvm_virtgpu_handle args;
            memcpy(&args, in, sizeof(args));
            return resource_call(drm, op, args.handle, out);
        }
        break;
    }
    case DROIDVM_VIRTGPU_EXECBUFFER:
        if (out_size == sizeof(struct droidvm_virtgpu_execbuffer_reply))
            return submit(drm, in, in_size, out);
        break;
    default:
        return kIOReturnUnsupported;
    }
    return kIOReturnBadArgument;
}

kern_return_t yudi_xnudrm_call(struct yudi_xnudrm *drm, uint32_t op,
                              const void *in, size_t in_size, void *out, size_t out_size)
{
    if (!drm || (in_size && !in) || (out_size && !out))
        return kIOReturnBadArgument;
    if (op == DROIDVM_VIRTGPU_WAIT_FENCE) {
        if (in_size != sizeof(struct droidvm_virtgpu_wait_fence) || out_size)
            return kIOReturnBadArgument;
        struct droidvm_virtgpu_wait_fence args;
        memcpy(&args, in, sizeof(args));
        return wait_fence(drm, &args);
    }

    pthread_mutex_lock(&drm->lock);
    kern_return_t kr = call_locked(drm, op, in, in_size, out, out_size);
    pthread_mutex_unlock(&drm->lock);
    return kr;
}
