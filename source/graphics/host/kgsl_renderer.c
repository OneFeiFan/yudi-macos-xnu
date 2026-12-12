/*
 * Copyright 2022 Google LLC
 * Copyright 2026 DroidVM
 * SPDX-License-Identifier: MIT
 *
 * KGSL native-context backend.
 *
 * This is the KGSL analogue of msm_renderer.c.  The guest runs stock
 * drm/msm (freedreno/turnip) userspace over vdrm/virtio and therefore speaks
 * the *msm* wire protocol (msm_proto.h) and registers under
 * VIRTGPU_DRM_CONTEXT_MSM.  The host GPU on this device is a Qualcomm KGSL
 * character device (/dev/kgsl-3d0), not a DRM/msm device.  So this backend
 * implements the msm protocol server on top of KGSL ioctls.
 *
 * Three impedance mismatches between the msm protocol and KGSL are bridged
 * here:
 *
 *  1) Guest-assigned iova.  The msm protocol has the guest pick the GPU VA of
 *     every BO (util_vma_heap over [va_start, va_start+va_size)) and send it
 *     in GEM_NEW/GEM_SET_IOVA; the host must place the BO at exactly that VA.
 *     KGSL's GPUMEM_ALLOC_ID / GPUOBJ_IMPORT assign their *own* gpuaddr and
 *     provide no way to pin an arbitrary one.  We bridge this with a single
 *     giant Virtual Buffer Object (VBO) per context that reserves the whole
 *     reported VA range; each BO is bound into the VBO at
 *     target_offset = guest_iova - vbo_base via GPUMEM_BIND_RANGES.  Binding
 *     adds a *second* mapping at the guest iova -- the child keeps its own
 *     unused KGSL-assigned gpuaddr, so there is no conflict.
 *
 *  2) Exportable memory.  KGSL can only *import* dmabufs, never export them,
 *     but the guest needs the BO as a HOST3D blob (dmabuf) it can map and that
 *     the display pipeline can scan out.  So the backing is allocated from a
 *     dma-heap (exportable dmabuf) and then GPUOBJ_IMPORT'ed into KGSL.  The
 *     same dmabuf fd is what get_blob() hands back -- which flows through the
 *     existing share66 GuestAccept path exactly like gfxstream today.
 *
 *  3) Fence seqno.  The msm protocol has the guest assign the submit seqno
 *     (MSM_SUBMIT_FENCE_SN_IN).  KGSL normally assigns its own timestamp, but
 *     KGSL_CONTEXT_USER_GENERATED_TS lets us pass the guest seqno straight
 *     through as the KGSL timestamp, so the two timelines stay identical.  A
 *     sync_file fd for the vdrm ring fence is obtained from the completed
 *     submit via TIMESTAMP_EVENT(FENCE) and fed to drm_timeline.
 */

#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <sys/types.h>

#include <linux/dma-heap.h>
#include <linux/memfd.h>
#include <linux/udmabuf.h>

#ifdef __ANDROID__
#include <android/log.h>
#endif

/* The vendored KGSL/msm uapi headers carry the kernel's __user annotation,
 * which is not defined in a pure userspace build; neutralise it.
 */
#ifndef __user
#define __user
#endif

#include "virgl_context.h"
#include "virgl_util.h"
#include "virglrenderer.h"

#include "util/hash_table.h"
#include "util/list.h"
#include "util/macros.h"
#include "util/os_file.h"
#include "util/u_atomic.h"

#include "drm_context.h"
#include "drm_fence.h"
#include "drm_hw.h"
#include "drm_util.h"

#include "drm-uapi/msm_drm.h" /* msm wire structs: drm_msm_param, submit_bo/cmd */
#include "msm/msm_proto.h"
#include "kgsl/msm_kgsl.h"
#include "kgsl/kgsl_renderer.h"

/*
 * The VBO reserves the guest's entire GPU VA range.  It is virtual-only
 * (no backing until children are bound), so a large reservation is cheap.
 * We probe the largest size the kernel accepts, walking down this ladder, and
 * report the achieved size as va_size in the capset.
 */
static const uint64_t vbo_size_ladder[] = {
   0x10000000000ull, /* 1 TiB   */
   0x04000000000ull, /* 256 GiB */
   0x02000000000ull, /* 128 GiB */
   0x01000000000ull, /* 64 GiB  */
   0x00400000000ull, /* 16 GiB  */
   0x00100000000ull, /* 4 GiB   */
};

/* Keep 2 GiB per process. 32 live Metal contexts already fill the old 64 GiB
 * window before a video player opens. On A725 only, try 48 or 40 slots first.
 * The larger windows must leave a separate contiguous range for native BOs
 * and dma-buf imports. The probe VBO is virtual only and freed immediately. */
static const uint64_t a725_vbo_sizes[] = {
   96ull << 30, 80ull << 30, 64ull << 30, 16ull << 30, 4ull << 30,
};
#define A725_IMPORT_HEADROOM (16ull << 30)

/* Filled at probe, consumed at context create.  Global because the capset is
 * global; every context must reproduce the same VA layout.
 */
static uint64_t g_va_start;
static uint64_t g_va_size;
static uint64_t g_chip_id;
static uint32_t g_gpu_id;
static uint32_t g_gmem_size;
static uint64_t g_gmem_base;
static uint32_t g_highest_bank_bit;
static uint64_t g_uche_trap_base;
static unsigned g_nr_timelines;

/* KGSL reports Adreno 830 as the canonical FD chip id below.  The fuse byte
 * is stripped during probe, so this also covers revisions such as 0x44050001.
 */
#define KGSL_A830_CHIP_ID UINT64_C(0x44050000)

/* Aggregate tracing for the host-side arena and fence paths.  It is enabled by
 * default; set CROSVM_KGSL_DIAG=0 to disable it.  Counters are process-wide
 * because the arena is shared by all KGSL contexts in the renderer process. */
struct kgsl_diag_stats {
   uint64_t attach_calls;
   uint64_t arena_imports;
   uint64_t dmabuf_imports;
   uint64_t opaque_exports;
   uint64_t arena_opaque_exports;
   uint64_t shmem_blob_exports;
   uint64_t paged_blob_exports;
   uint64_t arena_blob_exports;
   uint64_t dmabuf_blob_exports;
   uint64_t immediate_fences;
   uint64_t queued_fences;
   uint64_t wait_calls;
   uint64_t wait_timeouts;
   uint64_t wait_errors;
   uint64_t wait_ns;
};

static struct {
   pthread_once_t once;
   bool enabled;
   struct kgsl_diag_stats stats;
} g_kgsl_diag = {
   .once = PTHREAD_ONCE_INIT,
};

static void
kgsl_diag_log(const char *fmt, ...)
{
   va_list va;

   va_start(va, fmt);
#ifdef __ANDROID__
   __android_log_vprint(ANDROID_LOG_ERROR, "crosvm", fmt, va);
#else
   vfprintf(stderr, fmt, va);
   fputc('\n', stderr);
   fflush(stderr);
#endif
   va_end(va);
}

static void
kgsl_diag_init_once(void)
{
   const char *env = getenv("CROSVM_KGSL_DIAG");
   g_kgsl_diag.enabled = !env || strcmp(env, "0") != 0;
   if (g_kgsl_diag.enabled)
      kgsl_diag_log("KGSL_DIAG enabled");
}

static bool
kgsl_diag_enabled(void)
{
   pthread_once(&g_kgsl_diag.once, kgsl_diag_init_once);
   return g_kgsl_diag.enabled;
}

/* WAITTIMESTAMP_CTXTID is slower than the sync_file path on Adreno 830.
 * Keep the optimization enabled for other GPUs, while allowing explicit A/B
 * overrides without changing the default behavior for existing devices. */
static bool
kgsl_use_wait_timestamp(void)
{
   if (getenv("NCTX_NO_WAITTS"))
      return false;
   if (getenv("NCTX_WAITTS"))
      return true;
   return g_chip_id != KGSL_A830_CHIP_ID;
}

static void
kgsl_diag_report(const char *where)
{
   const struct kgsl_diag_stats *s = &g_kgsl_diag.stats;

   if (!kgsl_diag_enabled())
      return;

   kgsl_diag_log("KGSL_DIAG where=%s attach=%" PRIu64
           " arena_import=%" PRIu64 " dmabuf_import=%" PRIu64
           " opaque_export=%" PRIu64 " arena_opaque_export=%" PRIu64
           " shmem_blob=%" PRIu64 " paged_blob=%" PRIu64
           " arena_blob=%" PRIu64 " dmabuf_blob=%" PRIu64
           " fence_immediate=%" PRIu64 " fence_queued=%" PRIu64
           " wait=%" PRIu64 " timeout=%" PRIu64 " error=%" PRIu64
           " wait_ms=%" PRIu64,
           where,
           p_atomic_read(&s->attach_calls),
           p_atomic_read(&s->arena_imports),
           p_atomic_read(&s->dmabuf_imports),
           p_atomic_read(&s->opaque_exports),
           p_atomic_read(&s->arena_opaque_exports),
           p_atomic_read(&s->shmem_blob_exports),
           p_atomic_read(&s->paged_blob_exports),
           p_atomic_read(&s->arena_blob_exports),
           p_atomic_read(&s->dmabuf_blob_exports),
           p_atomic_read(&s->immediate_fences),
           p_atomic_read(&s->queued_fences),
           p_atomic_read(&s->wait_calls),
           p_atomic_read(&s->wait_timeouts),
           p_atomic_read(&s->wait_errors),
           p_atomic_read(&s->wait_ns) / 1000000);
}

/* The single VBO shared by every context (see kgsl_renderer_create).  Allocated
 * once at probe and kept alive for the renderer's lifetime by g_keeper_fd (the
 * probe fd is closed by drm_renderer_init; KGSL memory is freed when the last fd
 * of the process closes, so we hold one open).
 */
static uint32_t g_vbo_id;
static int g_keeper_fd = -1;

struct kgsl_arena_extent {
   uint64_t offset;
   uint64_t size;
   uint32_t refs;
   struct kgsl_arena_extent *next;
};

static struct {
   pthread_mutex_t lock;
   bool initialized;
   bool enabled;
   int fd;
   uint8_t *host_va;
   uint64_t size;
   struct kgsl_arena_extent *free_list;
   struct kgsl_arena_extent *allocations;
} g_blob_arena = {
   .lock = PTHREAD_MUTEX_INITIALIZER,
   .fd = -1,
};

/* Per-context VA slicing: KGSL pagetables are per-process, so every guest
 * process's turnip shares one host VBO.  All guests allocate iovas from the
 * same capset va_start, so concurrent clients (gnome-shell + Xwayland +
 * greeter + ...) clobber each other's VBO bindings — the deterministic
 * CP opcode-0 faults and smashed desktop geometry.  Each context therefore
 * gets a disjoint slice of the VBO, handed to the guest via GET_PARAM
 * (MSM_PARAM_VA_START/VA_SIZE), which the patched guest prefers over the
 * (global) capset values. */
/* Slice geometry is derived once at init from the *actual* VBO size KGSL
 * granted (g_va_size), not hardcoded: the slice *count* scales with the VBO so
 * a larger VA range yields more concurrent contexts rather than a fixed 32.
 * We carve as many slices as fit at KGSL_VA_SLICE_MIN (turnip treats va_size as
 * this context's entire GPU VA budget, so a slice must not shrink below it),
 * capped by the used-bitmask width (KGSL_VA_MAX_SLICES), then spread the whole
 * VBO evenly across them.  A 64GB VBO -> 32 x 2GB; a 128GB VBO -> 64 x 2GB; a
 * 256GB VBO -> 64 x 4GB (bitmask-capped); a 16GB VBO auto-drops to 8 x 2GB
 * instead of starving each context. */
#define KGSL_VA_MAX_SLICES 64
#define KGSL_VA_SLICE_MIN  (2ull << 30)
static pthread_mutex_t g_va_slices_lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t g_va_slices_used; /* bitmask; bit i = slice i in use */
static uint64_t g_va_slice_size;  /* per-context slice size (set at init) */
static unsigned g_va_nslices;     /* number of slices carved (<= KGSL_VA_MAX_SLICES) */

static const char dma_heap_path[] = "/dev/dma_heap/system";
static const char fki_dma_heap_path[] = "/dev/dma_heap/qcom,user-contig";

enum { FKI_GUEST_PAGE_SIZE = 16384, FKI_GROUP_HEAP_MAX_BYTES = 64 * 1024 * 1024 };
/* 16 bytes/range at 4 KiB granularity, with room for transport headers.
 * This is a protocol limit, not a physical memory reservation. */
#define FKI_ALIAS_MAX_BYTES (UINT64_C(1) << 30)
enum { FKI_SYSTEM_PAGE_HEADS_MAX_BYTES = 8 * 1024 * 1024 };

/* Set by the matching daemon before it dispatches any allocations. */
static bool g_system_page_heads_enabled;

struct fki_shm_alloc {
   uint64_t size, pa, size_out;
};
#define FKI_SHM_ALLOC _IOWR('X', 2, struct fki_shm_alloc)

struct fki_hostcall_xlate {
   uint64_t va, len, pa, count;
};
#define FKI_HOSTCALL_XLATE _IOWR('X', 1, struct fki_hostcall_xlate)

/*
 * KGSL object: extends drm_object with KGSL-specific bookkeeping.
 *
 *  - mem_id:     KGSL GPU memory id (from GPUOBJ_IMPORT), used to free and to
 *                identify the child in BIND_RANGES.
 *  - dmabuf_fd:  the backing fd (from dma-heap), mmap'd for GEM_UPLOAD and
 *                exported only for a guest-mappable blob.
 *  - iova:       guest-assigned GPU VA where the BO is bound in the VBO
 *                (0 == not currently bound).
 *  - blob_size:  page-aligned size, i.e. the VA span reserved in the VBO.
 */
enum {
   YUDI_MSM_PARAM_NATIVE_BO = 0x59440001u,
   YUDI_MSM_PARAM_NATIVE_BO_READONLY = 0x59440002u,
   YUDI_MSM_PARAM_NATIVE_BO_HOST_ONLY = 0x59440003u,
   YUDI_MSM_PARAM_GROUP_WAIT_MIN = 0x59440004u,
   YUDI_MSM_BO_GROUP_YIELD = 0x10000000u,
   YUDI_MSM_BO_GROUP_TRY = 0x08000000u,
   YUDI_MSM_BO_NATIVE = 0x40000000u,
   YUDI_MSM_BO_NATIVE_HOST_ONLY = 0x20000000u,
   YUDI_NATIVE_BO_ALIGN_SHIFT = 14,
};

struct kgsl_native_bo_rsp {
   struct vdrm_ccmd_rsp hdr;
   int32_t ret;
   uint64_t iova;
};
_Static_assert(sizeof(struct kgsl_native_bo_rsp) == 16, "native BO response layout");

struct kgsl_native_wait {
   uint64_t queue_generation;
   uint32_t queue_id;
   uint32_t timestamp;
};

struct kgsl_object {
   struct drm_object base;
   uint32_t mem_id;
   int dmabuf_fd;      /* the blob-backing fd: a THP memfd for our BOs, or an
                        * imported dmabuf for external (attach_resource) BOs */
   void *host_map;     /* our own mapping of a memfd BO (kept for the KGSL
                        * useraddr import lifetime; NULL for imported dmabufs) */
   uint64_t host_map_size;
   uint64_t *system_page_heads; /* original system heap, offset zero */
   uint64_t iova;
   uint64_t blob_size;
   uint32_t flags;
   bool exported   : 1;
   bool exportable : 1;
   bool is_shm     : 1; /* backing is a memfd (SHM blob) vs an imported dmabuf */
   bool arena_backed : 1;
   bool native_bo    : 1;
   bool host_only    : 1;
   uint64_t sealed_ib_address;
   size_t sealed_ib_length;
   struct kgsl_native_wait *native_waits;
   unsigned native_wait_count;
   struct kgsl_object *native_next;
   uint64_t arena_offset;
   /* Paged arena BO (mem_id == 0): scattered arena backing, stitched to the
    * contiguous iova via multi-entry BIND_RANGES; map is a MAP_FIXED stitch of
    * the arena memfd (owned, munmap on free). */
   struct msm_gem_new_run *runs;
   uint32_t nr_runs;
   uint8_t *map;
   /* Host-observed identities, not guest recording generations. */
   uint64_t diagnostic_generation;
   uint64_t upload_generation;
};
static uint64_t g_kgsl_object_generation;
DEFINE_CAST(drm_object, kgsl_object)

struct kgsl_submitqueue_state {
   unsigned ring_idx;
   uint32_t last_timestamp;
   bool outstanding;
   uint64_t generation;
   uint32_t retired_timestamp;
   bool retired_valid;
};

/* Diagnostic metadata only: one record per actual pending submission plus
 * the dispatcher submission in progress. KGSL admission bounds the pending
 * set; a newer submit never replaces an unretired record. No BO bytes or
 * extra DMA allocations are retained by this ledger. */
struct kgsl_submit_object {
   uint64_t generation, upload_generation, address, bytes;
   uint32_t native_id, handle, resource_id, blob_id;
   bool host_only, pending_close;
};

struct kgsl_submit_span {
   struct kgsl_submit_object object;
   uint64_t address, bytes, parent, before, after, at_submit;
   size_t packet_dword;
   unsigned depth, opcode, group;
};

struct kgsl_ib_coverage {
   unsigned top;
   unsigned nested;
   unsigned missing_top;
   unsigned missing_nested;
   unsigned depth_skips;
   unsigned cycle_skips;
   unsigned cache_hits;
   unsigned cache_replacements;
   unsigned linear_lookups;
   unsigned indexed_lookups;
   unsigned partial_top;
   unsigned partial_nested;
};

struct kgsl_submit_record {
   struct kgsl_ib_coverage coverage;
   uint64_t queue_generation;
   uint64_t sequence;
   uint64_t mono_ns;
   uint64_t publish_ns;
   uint32_t queue_id;
   uint32_t timestamp;
   unsigned ring;
   unsigned ibs;
   int submit_errno;
   struct kgsl_submit_record *next;
   struct kgsl_submit_span *spans;
   unsigned span_count, span_capacity;
   struct kgsl_submit_object *objects;
   unsigned object_count;
   bool spans_missing, objects_missing;
};

struct kgsl_submit_fault {
   const char *event;
   uint32_t queue_id;
   uint32_t timestamp;
   uint32_t fault_timestamp;
   int fault_count;
   int error;
   bool is_wait;
   bool is_property_error;
   bool dump;
};

struct kgsl_context {
   struct drm_context base;

   /* Chosen once at context creation so submissions cannot change mode if the
    * process environment is modified later. */
   bool use_wait_timestamp;
   bool use_context_faults;
   unsigned int wait_faulted;

   bool trace_submit_history;
   pthread_mutex_t submit_history_lock;
   uint64_t submit_history_sequence;
   bool submit_history_dumped;
   bool submit_history_wait_logged;
   bool submit_history_property_logged;
   struct kgsl_submit_record *submit_history;
   unsigned submit_history_count, submit_history_gaps;
   bool submit_history_retire_logged;

   struct msm_shmem *shmem;

   /* The per-context VBO that owns the whole guest VA range. */
   uint32_t vbo_id;
   uint64_t vbo_base;

   /* dma-heap fd for exportable backing allocations. */
   int dma_heap_fd;
   const char *fki_group_heap;
   uint64_t fki_group_min_bytes;
   bool fki_group_fallback;
   bool fki_group_fast_fallback;
   bool fki_small_fast_unsupported;
   bool fki_video_group_first;
   bool fki_alias_pages; /* requested by this client, never process-wide */
   bool dma_heap_backing;
   bool fki_pages;
   bool trace_alloc;
   bool native_bos;
   bool native_first_alloc_logged;
   bool native_teardown_retired;
   bool publish_guest_ibs;
   bool guard_guest_ibs;
   bool ib_partial_reported;
   bool ib_reject_reported;
   uint64_t queue_generation;
   struct kgsl_object *native_pending;

   /* This context's disjoint VA slice (see g_va_slices_used). */
   uint64_t va_slice_base;
   uint64_t va_slice_size;
   int va_slice_idx;

   /* The blessed arena object (gem_new covering the whole reported VA range):
    * one backing + one bind + one guest map for the context's lifetime; every
    * non-SCANOUT BO afterwards is bookkeeping aliasing into it.  NULL until
    * the guest blesses (legacy guests never do — full per-BO path remains). */
   struct kgsl_object *arena;

   /* blob_id 0 (the msm shmem control buffer) sub-allocated from the
    * pre-shared blob arena instead of its own memfd; the range must be
    * detached before drm_context_deinit() (see kgsl_renderer_destroy). */
   bool shmem_arena_backed;
   uint64_t shmem_arena_offset;

   /* Each draw context has its own hardware timeline, even if several share one ring. */
   struct hash_table *submitqueues;
   bool slice_reclaim_uncertain;
   bool slice_unbound;

   struct drm_timeline timelines[];
};
DEFINE_CAST(drm_context, kgsl_context)

/*
 * ---------------------------------------------------------------------------
 * Low-level KGSL helpers
 * ---------------------------------------------------------------------------
 */

static int
kgsl_ioctl_retry(int fd, unsigned long request, void *arg, bool retry_eagain)
{
   int ret;
   do {
      ret = ioctl(fd, request, arg);
   } while (ret == -1 && (errno == EINTR || (retry_eagain && errno == EAGAIN)));
   return ret;
}

static int
kgsl_ioctl(int fd, unsigned long request, void *arg)
{
   return kgsl_ioctl_retry(fd, request, arg, true);
}

/* Guest turnip allocates every BO from the VA range returned by GET_PARAM.
 * That range is per renderer context in the KGSL nctx backend, even though
 * the backing VBO is shared by the host process. Keep the check overflow-safe
 * because both endpoints are guest-controlled 64-bit values. */
static bool
kgsl_iova_in_slice(const struct kgsl_context *kctx, uint64_t iova,
                   uint64_t size)
{
   if (!size || size > kctx->va_slice_size || iova < kctx->va_slice_base)
      return false;

   return iova - kctx->va_slice_base <= kctx->va_slice_size - size;
}

static bool
kgsl_relax_slice_checks(void)
{
   return getenv("NCTX_RELAX_SLICE") != NULL;
}

/* The KGSL fault log reports the address actually dereferenced by the GPU,
 * while the submit log reports only the IB start.  During a reproduction we
 * can therefore look for a 64-bit field carrying the fault's low dword.  The
 * default is the low dword from the current 0x31008fd438 fault; override it
 * with NCTX_IB_FAULT_LO32=0x... for a later fault. */
static bool
kgsl_nctx_fault_low32(uint32_t *out)
{
   const char *value = getenv("NCTX_IB_FAULT_LO32");
   if (!value || !*value)
      value = "0x008fd438";

   char *end = NULL;
   errno = 0;
   unsigned long long parsed = strtoull(value, &end, 0);
   if (errno || end == value || *end || parsed > UINT32_MAX)
      return false;

   *out = (uint32_t)parsed;
   return true;
}

static int
kgsl_va_slice_claim(void)
{
   int idx = -1;

   pthread_mutex_lock(&g_va_slices_lock);
   for (unsigned i = 0; i < g_va_nslices; i++) {
      if (!(g_va_slices_used & (1ull << i))) {
         idx = i;
         g_va_slices_used |= 1ull << i;
         break;
      }
   }
   pthread_mutex_unlock(&g_va_slices_lock);

   return idx;
}

static void
kgsl_va_slice_release(struct kgsl_context *kctx)
{
   if (kctx->va_slice_idx < 0)
      return;

   pthread_mutex_lock(&g_va_slices_lock);
   g_va_slices_used &= ~(1ull << kctx->va_slice_idx);
   pthread_mutex_unlock(&g_va_slices_lock);
   kctx->va_slice_idx = -1;
}

static int
kgsl_getprop(int fd, unsigned int type, void *value, size_t size)
{
   struct kgsl_device_getproperty req = {
      .type = type,
      .value = value,
      .sizebytes = size,
   };
   return kgsl_ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &req);
}

static uint64_t
kgsl_monotonic_ns(void)
{
   struct timespec now;
   if (clock_gettime(CLOCK_MONOTONIC, &now))
      return 0;
   return (uint64_t)now.tv_sec * NSEC_PER_SEC + now.tv_nsec;
}

/* YUDI_SUBMIT_HISTORY_CORE_BEGIN: also compiled verbatim by the fixture. */
static uint64_t
kgsl_history_fingerprint(const void *data, size_t bytes)
{
   const uint8_t *p = data;
   uint64_t hash = UINT64_C(14695981039346656037);
   for (size_t i = 0; i < bytes; i++)
      hash = (hash ^ p[i]) * UINT64_C(1099511628211);
   return hash;
}

static void
kgsl_submit_record_clear(struct kgsl_submit_record *record)
{
   free(record->spans);
   free(record->objects);
   record->spans = NULL;
   record->objects = NULL;
}

static uint64_t
kgsl_submit_history_begin(struct kgsl_context *kctx,
                          struct kgsl_submit_record *input)
{
   struct kgsl_submit_record *record = malloc(sizeof(*record));
   pthread_mutex_lock(&kctx->submit_history_lock);
   if (!record || kctx->submit_history_dumped) {
      if (!record)
         ++kctx->submit_history_gaps;
      pthread_mutex_unlock(&kctx->submit_history_lock);
      free(record);
      kgsl_submit_record_clear(input);
      return 0;
   }
   *record = *input;
   input->spans = NULL;
   input->objects = NULL;
   record->mono_ns = kgsl_monotonic_ns();
   record->submit_errno = EINPROGRESS;
   record->sequence = ++kctx->submit_history_sequence;
   record->next = kctx->submit_history;
   kctx->submit_history = record;
   ++kctx->submit_history_count;
   const uint64_t sequence = record->sequence;
   if (sequence == 1) {
      const struct kgsl_submit_span *span = record->span_count ? record->spans : NULL;
      drm_err("YUDI_KGSL_SUBMIT_DIAG_READY ctx=%u ts=%u queue_gen=%" PRIu64
              " objects=%u spans=%u objects_missing=%u spans_missing=%u"
              " before=%" PRIx64 " after=%" PRIx64 " at_submit=%" PRIx64
              " guest_record_gen=unavailable gpu_read=unavailable",
              record->queue_id, record->timestamp, record->queue_generation,
              record->object_count, record->span_count, record->objects_missing,
              record->spans_missing, span ? span->before : 0,
              span ? span->after : 0, span ? span->at_submit : 0);
   }
   pthread_mutex_unlock(&kctx->submit_history_lock);
   return sequence;
}

static void
kgsl_submit_history_end(struct kgsl_context *kctx, uint64_t sequence, int error)
{
   if (!sequence)
      return;
   pthread_mutex_lock(&kctx->submit_history_lock);
   for (struct kgsl_submit_record *r = kctx->submit_history; r; r = r->next) {
      if (r->sequence == sequence) {
         r->submit_errno = error;
         break;
      }
   }
   pthread_mutex_unlock(&kctx->submit_history_lock);
}

/* Caller supplies a successful, fault-checked RETIRED timestamp for this
 * exact queue generation. Merely querying a property is not retirement. */
static void
kgsl_submit_history_retire(struct kgsl_context *kctx, uint32_t queue_id,
                           uint64_t generation, uint32_t timestamp)
{
   pthread_mutex_lock(&kctx->submit_history_lock);
   unsigned released = 0;
   if (!kctx->submit_history_dumped &&
       !__atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE)) {
      struct kgsl_submit_record **next = &kctx->submit_history;
      while (*next) {
         struct kgsl_submit_record *r = *next;
         if (r->queue_id != queue_id || r->queue_generation != generation ||
             r->submit_errno || (int32_t)(timestamp - r->timestamp) < 0) {
            next = &r->next;
            continue;
         }
         *next = r->next;
         --kctx->submit_history_count;
         kgsl_submit_record_clear(r);
         free(r);
         ++released;
      }
   }
   if (released && !kctx->submit_history_retire_logged) {
      kctx->submit_history_retire_logged = true;
      drm_err("YUDI_KGSL_SUBMIT_DIAG_RETIRED ctx=%u queue_gen=%" PRIu64
              " retired_ts=%u released=%u pending=%u", queue_id, generation,
              timestamp, released, kctx->submit_history_count);
   }
   pthread_mutex_unlock(&kctx->submit_history_lock);
}

static void
kgsl_submit_history_fini(struct kgsl_context *kctx)
{
   while (kctx->submit_history) {
      struct kgsl_submit_record *r = kctx->submit_history;
      kctx->submit_history = r->next;
      kgsl_submit_record_clear(r);
      free(r);
   }
   kctx->submit_history_count = 0;
}

static void
kgsl_submit_history_fault(struct kgsl_context *kctx,
                          const struct kgsl_submit_fault *fault)
{
   if (!kctx->trace_submit_history)
      return;
   pthread_mutex_lock(&kctx->submit_history_lock);
   const bool first_wait = fault->is_wait && !kctx->submit_history_wait_logged;
   const bool first_property = fault->is_property_error &&
      !kctx->submit_history_property_logged;
   const bool first_fault = fault->dump && !kctx->submit_history_dumped;
   kctx->submit_history_wait_logged |= first_wait;
   kctx->submit_history_property_logged |= first_property;
   kctx->submit_history_dumped |= first_fault;
   if (first_wait || first_property)
      drm_err("YUDI_KGSL_FIRST_FENCE_IOCTL event=%s ctx=%u ts=%u errno=%d",
              fault->event, fault->queue_id, fault->timestamp, fault->error);
   if (!first_fault) {
      pthread_mutex_unlock(&kctx->submit_history_lock);
      return;
   }
   /* Freeze before logging. Retirement and concurrent new submissions can
    * neither free nor replace this list. Keep it through context teardown. */
   drm_err("YUDI_KGSL_SUBMIT_HISTORY event=%s slice=%d ctx=%u ts=%u errno=%d"
           " fault_ts=%u fault_count=%d entries=%u gaps=%u frozen=1"
           " guest_record_gen=unavailable gpu_read=unavailable",
           fault->event, kctx->va_slice_idx, fault->queue_id, fault->timestamp,
           fault->error, fault->fault_timestamp, fault->fault_count,
           kctx->submit_history_count, kctx->submit_history_gaps);
   const uint32_t target = fault->fault_count > 0 ? fault->fault_timestamp : fault->timestamp;
   bool found = false;
   for (const struct kgsl_submit_record *r = kctx->submit_history; r; r = r->next) {
      const struct kgsl_ib_coverage *c = &r->coverage;
      drm_err("YUDI_KGSL_SUBMIT_HISTORY_ITEM slice=%d seq=%" PRIu64
              " mono_ns=%" PRIu64 " ctx=%u queue_gen=%" PRIu64
              " ts=%u ring=%u submit_errno=%d ibs=%u publish_walk=%u"
              " top=%u nested=%u missing_top=%u missing_nested=%u"
              " depth_skips=%u cycle_skips=%u cache_hits=%u cache_replacements=%u"
              " partial_top=%u partial_nested=%u linear_lookups=%u"
              " indexed_lookups=%u publish_ns=%" PRIu64
              " objects=%u spans=%u objects_missing=%u spans_missing=%u",
              kctx->va_slice_idx, r->sequence, r->mono_ns, r->queue_id,
              r->queue_generation, r->timestamp, r->ring, r->submit_errno,
              r->ibs, kctx->publish_guest_ibs, c->top, c->nested, c->missing_top,
              c->missing_nested, c->depth_skips, c->cycle_skips, c->cache_hits,
              c->cache_replacements, c->partial_top, c->partial_nested,
              c->linear_lookups, c->indexed_lookups, r->publish_ns,
              r->object_count, r->span_count, r->objects_missing, r->spans_missing);
      if (r->queue_id != fault->queue_id || r->timestamp != target)
         continue;
      found = true;
      for (unsigned i = 0; i < r->object_count; i++) {
         const struct kgsl_submit_object *o = &r->objects[i];
         drm_err("YUDI_KGSL_SUBMIT_OBJECT seq=%" PRIu64 " object_gen=%" PRIu64
                 " host_upload_gen=%" PRIu64 " id=%u handle=%u res=%u blob=%u"
                 " iova=0x%" PRIx64 " bytes=%" PRIu64 " host_only=%u pending_close=%u",
                 r->sequence, o->generation, o->upload_generation, o->native_id,
                 o->handle, o->resource_id, o->blob_id, o->address, o->bytes,
                 o->host_only, o->pending_close);
      }
      for (unsigned i = 0; i < r->span_count; i++) {
         const struct kgsl_submit_span *p = &r->spans[i];
         drm_err("YUDI_KGSL_SUBMIT_IB seq=%" PRIu64 " object_gen=%" PRIu64
                 " host_upload_gen=%" PRIu64 " id=%u res=%u address=0x%" PRIx64
                 " bytes=%" PRIu64 " depth=%u parent=0x%" PRIx64
                 " packet_dw=%zu opcode=%u group=%u before=%" PRIx64
                 " after=%" PRIx64 " at_submit=%" PRIx64
                 " cache_maintenance=issued gpu_read=unavailable",
                 r->sequence, p->object.generation, p->object.upload_generation,
                 p->object.native_id, p->object.resource_id, p->address, p->bytes,
                 p->depth, p->parent, p->packet_dword, p->opcode, p->group,
                 p->before, p->after, p->at_submit);
      }
   }
   if (!found)
      drm_err("YUDI_KGSL_SUBMIT_HISTORY_GAP ctx=%u ts=%u reason=target-not-recorded",
              fault->queue_id, target);
   pthread_mutex_unlock(&kctx->submit_history_lock);
}
/* YUDI_SUBMIT_HISTORY_CORE_END */

static int
kgsl_fence_status(struct kgsl_context *kctx, uint32_t ctx_id,
                  uint32_t timestamp, int error)
{
   if (!kctx->use_context_faults)
      return error;

   if (__atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE))
      return EPROTO;
   if (error)
      return error;

   struct kgsl_context_property_fault faults = {0};
   struct kgsl_context_property property = {
      .data = (uintptr_t)&faults,
      .size = sizeof(faults),
      .type = KGSL_CONTEXT_PROP_FAULTS,
      .contextid = ctx_id,
   };
   const int property_ret = kgsl_getprop(kctx->base.fd, KGSL_PROP_CONTEXT_PROPERTY,
                                         &property, sizeof(property));
   if (property_ret) {
      const int property_errno = errno;
      kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
         .event = "fault_property_ioctl", .queue_id = ctx_id,
         .timestamp = timestamp, .error = property_errno,
         .is_property_error = true, .dump = true,
      });
   } else if (faults.faults > 0) {
      if (!__atomic_exchange_n(&kctx->wait_faulted, 1, __ATOMIC_ACQ_REL)) {
         drm_err("YUDI_KGSL_FENCE_FAULT ctx=%u wait_ts=%u fault_ts=%u count=%d",
                 ctx_id, timestamp, faults.timestamp, faults.faults);
         kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
            .event = "fault_property", .queue_id = ctx_id,
            .timestamp = timestamp, .error = EPROTO, .dump = true,
            .fault_timestamp = faults.timestamp, .fault_count = faults.faults,
         });
      }
      return EPROTO;
   }
   return __atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE) ? EPROTO : 0;
}

/* Clean+invalidate [va, va+len) to the point of coherency.  DC CIVAC is
 * EL0-legal under SCTLR_EL1.UCI (Linux sets it), and arm64 D-caches are PIPT,
 * so this scrubs every alias of the underlying pages — including lines the
 * kernel dirtied while zero-filling fresh shmem folios. */
static void
kgsl_cache_clean_inv(void *va, size_t len)
{
#if defined(__aarch64__)
   uint64_t ctr;
   __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
   size_t line = 4u << ((ctr >> 16) & 0xf); /* DminLine, in bytes */
   uintptr_t p = (uintptr_t)va & ~(uintptr_t)(line - 1);
   uintptr_t end = (uintptr_t)va + len;
   for (; p < end; p += line)
      __asm__ volatile("dc civac, %0" ::"r"(p) : "memory");
   __asm__ volatile("dsb sy" ::: "memory");
#else
   (void)va;
   (void)len;
#endif
}

static bool
kgsl_parse_u64_env(const char *name, uint64_t *value)
{
   const char *str = getenv(name);
   if (!str || !*str)
      return false;

   char *end = NULL;
   errno = 0;
   unsigned long long parsed = strtoull(str, &end, 0);
   if (errno || !end || *end)
      return false;
   *value = parsed;
   return true;
}

static bool
kgsl_blob_arena_init(void)
{
   pthread_mutex_lock(&g_blob_arena.lock);
   if (g_blob_arena.initialized) {
      bool enabled = g_blob_arena.enabled;
      pthread_mutex_unlock(&g_blob_arena.lock);
      return enabled;
   }

   g_blob_arena.initialized = true;
   uint64_t fd_value, host_va, size;
   if (!kgsl_parse_u64_env("CROSVM_KGSL_ARENA_FD", &fd_value) ||
       !kgsl_parse_u64_env("CROSVM_KGSL_ARENA_HOST_VA", &host_va) ||
       !kgsl_parse_u64_env("CROSVM_KGSL_ARENA_SIZE", &size) ||
       fd_value > INT32_MAX || !host_va || !size ||
       (host_va | size) & (getpagesize() - 1) ||
       fcntl((int)fd_value, F_GETFD) < 0) {
      pthread_mutex_unlock(&g_blob_arena.lock);
      return false;
   }

   struct kgsl_arena_extent *extent = calloc(1, sizeof(*extent));
   if (!extent) {
      pthread_mutex_unlock(&g_blob_arena.lock);
      return false;
   }
   extent->size = size;
   g_blob_arena.fd = (int)fd_value;
   g_blob_arena.host_va = (uint8_t *)(uintptr_t)host_va;
   g_blob_arena.size = size;
   g_blob_arena.free_list = extent;
   g_blob_arena.enabled = true;
   pthread_mutex_unlock(&g_blob_arena.lock);

   drm_log("pre-shared blob arena: fd=%d host_va=%p size=0x%" PRIx64,
           g_blob_arena.fd, g_blob_arena.host_va, g_blob_arena.size);
   return true;
}

static bool
kgsl_blob_arena_alloc(uint64_t size, uint64_t *out_offset)
{
   if (!kgsl_blob_arena_init())
      return false;

   size = ALIGN_POT(size, getpagesize());
   struct kgsl_arena_extent *allocation = calloc(1, sizeof(*allocation));
   if (!allocation)
      return false;

   pthread_mutex_lock(&g_blob_arena.lock);
   struct kgsl_arena_extent **link = &g_blob_arena.free_list;
   while (*link && (*link)->size < size)
      link = &(*link)->next;
   if (!*link) {
      pthread_mutex_unlock(&g_blob_arena.lock);
      free(allocation);
      return false;
   }

   struct kgsl_arena_extent *extent = *link;
   *out_offset = extent->offset;
   extent->offset += size;
   extent->size -= size;
   if (!extent->size) {
      *link = extent->next;
      free(extent);
   }

   allocation->offset = *out_offset;
   allocation->size = size;
   allocation->refs = 1;
   allocation->next = g_blob_arena.allocations;
   g_blob_arena.allocations = allocation;
   pthread_mutex_unlock(&g_blob_arena.lock);
   drm_dbg("arena alloc off=0x%" PRIx64 " size=0x%" PRIx64 " refs=1",
           *out_offset, size);
   return true;
}

static bool
kgsl_blob_arena_retain(uint64_t offset, uint64_t size)
{
   size = ALIGN_POT(size, getpagesize());
   pthread_mutex_lock(&g_blob_arena.lock);
   struct kgsl_arena_extent *allocation = g_blob_arena.allocations;
   while (allocation &&
          (allocation->offset != offset || allocation->size != size))
      allocation = allocation->next;
   if (!allocation) {
      pthread_mutex_unlock(&g_blob_arena.lock);
      drm_err("arena retain unknown range off=0x%" PRIx64 " size=0x%" PRIx64,
              offset, size);
      return false;
   }

   uint32_t refs = ++allocation->refs;
   pthread_mutex_unlock(&g_blob_arena.lock);
   drm_dbg("arena retain off=0x%" PRIx64 " size=0x%" PRIx64 " refs=%u",
           offset, size, refs);
   return true;
}

static void
kgsl_blob_arena_free(uint64_t offset, uint64_t size)
{
   size = ALIGN_POT(size, getpagesize());

   pthread_mutex_lock(&g_blob_arena.lock);
   struct kgsl_arena_extent **allocation_link = &g_blob_arena.allocations;
   while (*allocation_link &&
          ((*allocation_link)->offset != offset ||
           (*allocation_link)->size != size))
      allocation_link = &(*allocation_link)->next;
   if (!*allocation_link) {
      pthread_mutex_unlock(&g_blob_arena.lock);
      drm_err("arena release unknown range off=0x%" PRIx64 " size=0x%" PRIx64,
              offset, size);
      return;
   }

   struct kgsl_arena_extent *extent = *allocation_link;
   if (--extent->refs) {
      uint32_t refs = extent->refs;
      pthread_mutex_unlock(&g_blob_arena.lock);
      drm_dbg("arena release off=0x%" PRIx64 " size=0x%" PRIx64 " refs=%u",
              offset, size, refs);
      return;
   }
   *allocation_link = extent->next;
   extent->next = NULL;

   struct kgsl_arena_extent **link = &g_blob_arena.free_list;
   while (*link && (*link)->offset < offset)
      link = &(*link)->next;
   extent->next = *link;
   *link = extent;

   if (extent->next && extent->offset + extent->size == extent->next->offset) {
      struct kgsl_arena_extent *next = extent->next;
      extent->size += next->size;
      extent->next = next->next;
      free(next);
   }

   struct kgsl_arena_extent *prev = NULL;
   for (struct kgsl_arena_extent *it = g_blob_arena.free_list;
        it && it != extent; it = it->next)
      prev = it;
   if (prev && prev->offset + prev->size == extent->offset) {
      prev->size += extent->size;
      prev->next = extent->next;
      free(extent);
   }
   pthread_mutex_unlock(&g_blob_arena.lock);
   drm_dbg("arena release off=0x%" PRIx64 " size=0x%" PRIx64 " refs=0",
           offset, size);
}

static uint64_t
kgsl_alloc_time_ns(void)
{
   struct timespec now;
   clock_gettime(CLOCK_MONOTONIC, &now);
   return (uint64_t)now.tv_sec * UINT64_C(1000000000) + now.tv_nsec;
}

static void
kgsl_trace_alloc(const char *pool, uint64_t bytes, uint64_t start, int error)
{
   if (start)
      drm_log("KGSL_ALLOC pool=%s bytes=%" PRIu64 " us=%" PRIu64 " errno=%d",
              pool, bytes, (kgsl_alloc_time_ns() - start) / 1000, error);
}

/* Allocate an exportable dmabuf from the selected dma-heap. */
static int
kgsl_dma_heap_alloc_raw(int heap_fd, uint64_t size, bool retry_eagain)
{
   struct dma_heap_allocation_data alloc = {
      .len = size,
      .fd_flags = O_RDWR | O_CLOEXEC,
   };
   return kgsl_ioctl_retry(heap_fd, DMA_HEAP_IOCTL_ALLOC, &alloc, retry_eagain) ? -1 : (int)alloc.fd;
}

static int
kgsl_dma_heap_alloc(int heap_fd, uint64_t size)
{
   int fd = kgsl_dma_heap_alloc_raw(heap_fd, size, true);
   if (fd < 0) {
      int error = errno;
      drm_err("DMA_HEAP_IOCTL_ALLOC(%" PRIu64 ") failed: %s", size, strerror(error));
      errno = error;
   }
   return fd;
}

/* Report only geometry; neither contents nor physical addresses leave the vector. */
static void
kgsl_trace_system_layout(const char *stage, size_t size, const uint64_t *pages,
                         size_t host_page)
{
   const int saved_errno = errno;
   const size_t groups = size / FKI_GUEST_PAGE_SIZE;
   const size_t pages_per_group = FKI_GUEST_PAGE_SIZE / host_page;
   size_t usable = 0, first_bad = groups, run = 0, usable_runs = 0, longest_run = 0;
   size_t bad_quarters[4] = {0};

   if (pages) {
      for (size_t group = 0; group < groups; group++) {
         const uint64_t *entry = pages + group * pages_per_group;
         bool intact = entry[0] && !(entry[0] & (FKI_GUEST_PAGE_SIZE - 1));
         for (size_t page = 1; intact && page < pages_per_group; page++)
            intact = entry[page] && entry[page] == entry[page - 1] + host_page;
         if (!intact) {
            if (first_bad == groups)
               first_bad = group;
            bad_quarters[group * ARRAY_SIZE(bad_quarters) / groups]++;
            run = 0;
            continue;
         }
         usable++;
         if (!run)
            usable_runs++;
         run++;
         longest_run = MAX2(longest_run, run);
      }
   }

   drm_log("KGSL_SYSTEM_LAYOUT stage=%s bytes=%zu groups=%zu usable=%zu first_bad=%zd "
           "bad_quarters=%zu,%zu,%zu,%zu usable_runs=%zu longest_run=%zu",
           stage, size, groups, usable, first_bad == groups ? (ssize_t)-1 : (ssize_t)first_bad,
           bad_quarters[0], bad_quarters[1], bad_quarters[2], bad_quarters[3],
           usable_runs, longest_run);
   errno = saved_errno;
}

/* XNU maps 16 KiB pages. A system DMA buffer may consist of several
 * nonadjacent physical runs as long as each guest page is aligned and intact.
 */
static bool
kgsl_fki_check_system_pages(int fd, size_t size, bool trace_alloc,
                            uint64_t **system_page_heads)
{
   const size_t host_page = 4096;
   const size_t page_count = size / host_page;
   int hc = open("/dev/xnu-hostcall", O_RDWR | O_CLOEXEC);
   if (hc < 0) {
      if (trace_alloc)
         kgsl_trace_system_layout("hostcall", size, NULL, host_page);
      return false;
   }

   uint64_t *pages = malloc(page_count * sizeof(*pages));
   void *map = mmap(NULL, size, PROT_READ, MAP_SHARED, fd, 0);
   bool ok = false;
   bool translated = false;
   if (pages && map != MAP_FAILED) {
      for (size_t i = 0; i < page_count; i++)
         (void)((volatile const uint8_t *)map)[i * host_page];

      struct fki_hostcall_xlate xlate = { (uintptr_t)map, size, (uintptr_t)pages, page_count };
      translated = ok = ioctl(hc, FKI_HOSTCALL_XLATE, &xlate) == 0;
      for (size_t i = 0; ok && i < page_count; i++) {
         const size_t offset = (i * host_page) & (FKI_GUEST_PAGE_SIZE - 1);
         ok = pages[i] != 0 && (offset ? pages[i] == pages[i - 1] + host_page :
                                         (pages[i] & (FKI_GUEST_PAGE_SIZE - 1)) == 0);
      }
   }
   if (!ok && trace_alloc) {
      const char *stage = translated ? "geometry" :
         !pages ? "vector" : map == MAP_FAILED ? "mmap" : "xlate";
      kgsl_trace_system_layout(stage, size, translated ? pages : NULL, host_page);
   }
   if (ok && g_system_page_heads_enabled && size <= FKI_SYSTEM_PAGE_HEADS_MAX_BYTES) {
      const size_t groups = size / FKI_GUEST_PAGE_SIZE;
      uint64_t *heads = malloc(groups * sizeof(*heads));
      if (heads) {
         for (size_t i = 0; i < groups; i++)
            heads[i] = pages[i * (FKI_GUEST_PAGE_SIZE / host_page)];
         *system_page_heads = heads;
      }
   }
   if (map != MAP_FAILED)
      munmap(map, size);
   free(pages);
   close(hc);
   return ok;
}

static uint64_t
kgsl_native_reap(struct kgsl_context *kctx, bool teardown_retired);

static const char kgsl_normal_fast_heap[] = "/dev/yudi,normal-fast";

static int
kgsl_fki_fast_group_alloc(struct kgsl_context *kctx, size_t size, int *allocation_error)
{
   *allocation_error = 0;
   int heap = open(kgsl_normal_fast_heap, O_RDONLY | O_CLOEXEC);
   if (heap < 0)
      return -1;

   const uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
   int fd = kgsl_dma_heap_alloc_raw(heap, size, false);
   *allocation_error = fd < 0 ? errno : 0;
   close(heap);
   kgsl_trace_alloc(kgsl_normal_fast_heap, size, start, *allocation_error);
   return fd;
}

enum kgsl_group_alloc_mode {
   KGSL_GROUP_LEGACY,
   KGSL_GROUP_YIELD,
   KGSL_GROUP_TRY,
};

static uint64_t
kgsl_group_wait_min(const struct kgsl_context *kctx)
{
   if (!kctx->fki_pages || !kctx->fki_group_heap ||
       !kctx->fki_group_min_bytes || !kctx->fki_group_fallback ||
       !kctx->fki_group_fast_fallback || strcmp(kctx->fki_group_heap, "/dev/yudi-dma16"))
      return 0;
   return MAX2(kctx->fki_group_min_bytes, 1024 * 1024);
}

static enum kgsl_group_alloc_mode
kgsl_group_mode(uint32_t flags)
{
   if (flags & YUDI_MSM_BO_GROUP_TRY)
      return KGSL_GROUP_TRY;
   return (flags & YUDI_MSM_BO_GROUP_YIELD) ? KGSL_GROUP_YIELD : KGSL_GROUP_LEGACY;
}

/* Returns a descriptor, -ENOMEM, or -EAGAIN for a cooperative request. */
static int
kgsl_fki_alloc_dmabuf(struct kgsl_context *kctx, size_t size,
                     uint64_t **system_page_heads, enum kgsl_group_alloc_mode mode)
{
   *system_page_heads = NULL;
   if (!size || (size & (FKI_GUEST_PAGE_SIZE - 1)))
      return -ENOMEM;

   const bool try_group = kctx->fki_group_heap && size >= kctx->fki_group_min_bytes;
   const bool video_group_first = kctx->fki_video_group_first &&
      (size == UINT64_C(27672576) || size == (UINT64_C(28) << 20));
   const bool group_after_system =
      try_group && kctx->fki_group_min_bytes && kctx->fki_group_fallback &&
      !video_group_first;
   const bool use_group_fast = kctx->fki_group_fast_fallback && group_after_system &&
      !strcmp(kctx->fki_group_heap, "/dev/yudi-dma16") &&
      size >= 1024 * 1024 && size <= 8 * 1024 * 1024;
   if (mode != KGSL_GROUP_LEGACY && !use_group_fast)
      return -ENOMEM;
   /* Only the paired kext can consume scattered 4K frames. Avoid probing
    * physical contiguity here: MAP translates once and pins its own VMA.
    * Limit the worst-case number of ranges to one hostcall. Keep TRY as
    * the bounded retry and preserve the dedicated video allocation order. */
   const bool alias_system = kctx->fki_alias_pages && !video_group_first &&
      size <= FKI_ALIAS_MAX_BYTES;
   const char *system_path = "/dev/dma_heap/system";
   if (alias_system && mode != KGSL_GROUP_TRY) {
      const int heap = open(system_path, O_RDONLY | O_CLOEXEC);
      if (heap >= 0) {
         uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
         int fd = kgsl_dma_heap_alloc(heap, size);
         int error = fd < 0 ? errno : 0;
         close(heap);
         kgsl_trace_alloc(system_path, size, start, error);
         if (fd >= 0)
            return fd;
      }
   }
   if (mode == KGSL_GROUP_TRY) {
      kgsl_native_reap(kctx, false);
      int error;
      const int fd = kgsl_fki_fast_group_alloc(kctx, size, &error);
      if (fd >= 0)
         return fd;
      return error == EAGAIN ? -EAGAIN : -ENOMEM;
   }

   /* A few pages of 16 KiB rarely need a CMA extent. An older
    * provider rejects these sizes; remember that for this context. */
   if (size < 64 * 1024 && !kctx->fki_small_fast_unsupported && kgsl_group_wait_min(kctx)) {
      int error;
      const int fd = kgsl_fki_fast_group_alloc(kctx, size, &error);
      if (fd >= 0)
         return fd;
      if (!error || error == EINVAL || error == ENOTTY)
         kctx->fki_small_fast_unsupported = true;
   }

   if (try_group && !group_after_system) {
      uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
      int fd = kgsl_dma_heap_alloc(kctx->dma_heap_fd, size);
      kgsl_trace_alloc(kctx->fki_group_heap, size, start, fd < 0 ? errno : 0);
      if (fd >= 0)
         return fd;
      if (!kctx->fki_group_fallback)
         return -ENOMEM;
   }

   const char *display_path = "/dev/dma_heap/qcom,display";
   bool deferred_group_wait = false;
   const char *paths[] = {
      size >= 64 * 1024 ? (alias_system ? NULL : system_path) : fki_dma_heap_path,
      /* Use the bounded, 16 KiB grouped heap after ordinary RAM fails its
       * layout check, before asking CMA for a large contiguous extent. */
      group_after_system ? kctx->fki_group_heap : NULL,
      display_path,
      size >= 64 * 1024 ? fki_dma_heap_path : NULL,
      /* Below the preferred size, use grouped backing only after the other heaps fail. */
      size <= FKI_GROUP_HEAP_MAX_BYTES && !try_group && kctx->fki_group_fallback
         ? kctx->fki_group_heap : NULL,
   };
   for (unsigned i = 0; i < ARRAY_SIZE(paths); i++) {
      if (!paths[i])
         continue;
      if (use_group_fast && paths[i] == kctx->fki_group_heap) {
         int error;
         int fd = kgsl_fki_fast_group_alloc(kctx, size, &error);
         if (fd >= 0)
            return fd;

         /* The fast endpoint returned its partial allocation before
          * EAGAIN. Try the contiguous heaps before waiting for groups. */
         if (error == EAGAIN || error == ENOMEM) {
            deferred_group_wait = error == EAGAIN;
            continue;
         }
      }
      const bool system = paths[i] == system_path;
      const bool reuse_fd = paths[i] == kctx->fki_group_heap ||
                            (paths[i] == fki_dma_heap_path && !kctx->fki_group_heap);
      int heap = reuse_fd ? kctx->dma_heap_fd : open(paths[i], O_RDONLY | O_CLOEXEC);
      if (heap < 0)
         continue;
      uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
      int fd = kgsl_dma_heap_alloc(heap, size);
      int error = fd < 0 ? errno : 0;
      if (!reuse_fd)
         close(heap);
      if (fd >= 0 && system &&
          !kgsl_fki_check_system_pages(fd, size, kctx->trace_alloc, system_page_heads)) {
         close(fd);
         fd = -1;
         error = EINVAL;
      }
      kgsl_trace_alloc(paths[i], size, start, error);
      if (fd >= 0)
         return fd;
   }
   if (deferred_group_wait) {
      /* Work can retire while the heap fallbacks are in progress. Drop
       * completed native references before waiting in the dispatch thread. */
      const uint64_t released = kgsl_native_reap(kctx, false);
      if (released) {
         int error;
         int fd = kgsl_fki_fast_group_alloc(kctx, size, &error);
         if (kctx->trace_alloc)
            drm_log("YUDI_KGSL_ALLOC_REAP slice=%d bytes=%zu native_ref_bytes=%" PRIu64
                    " grouped_retry_ok=%u", kctx->va_slice_idx, size, released, (unsigned)(fd >= 0));
         if (fd >= 0)
            return fd;
      }

      /* Reply first so the guest releases its RPC locks. The next
       * request can try the grouped heap without repeating the other heaps. */
      if (mode == KGSL_GROUP_YIELD)
         return -EAGAIN;
      uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
      int fd = kgsl_dma_heap_alloc(kctx->dma_heap_fd, size);
      kgsl_trace_alloc(kctx->fki_group_heap, size, start, fd < 0 ? errno : 0);
      return fd >= 0 ? fd : -ENOMEM;
   }
   return -ENOMEM;
}

/*
 * Allocate BO backing that crosvm's GuestAccept share can pin.  The share does
 * pin_user_pages_fast(FOLL_LONGTERM), which fails on ZONE_MOVABLE pages; this
 * device has no unmovable zone to migrate to.  A shmem THP (2 MiB) faulted here
 * is served by the gh_hugepage_reserve pool -> non-movable -> pinnable.  We back
 * the BO with a memfd (so it has an fd for the blob), fault it as a huge page,
 * and import it into KGSL by user address.  Returns the KGSL memory id (0 on
 * failure) and, on success, *out_memfd / *out_map / *out_map_size.
 */
/* Import a dmabuf into KGSL, returning its GPU memory id (0 on failure). */
static uint32_t
kgsl_import_dmabuf(int fd, int dmabuf_fd, uint32_t kgsl_flags)
{
   struct kgsl_gpuobj_import_dma_buf priv = {
      .fd = dmabuf_fd,
   };
   struct kgsl_gpuobj_import req = {
      .priv = (uintptr_t)&priv,
      .priv_len = sizeof(priv),
      .flags = kgsl_flags,
      .type = KGSL_USER_MEM_TYPE_DMABUF,
   };

   if (kgsl_ioctl(fd, IOCTL_KGSL_GPUOBJ_IMPORT, &req)) {
      drm_err("GPUOBJ_IMPORT failed: %s", strerror(errno));
      return 0;
   }

   return req.id;
}

#ifndef MADV_HUGEPAGE
#define MADV_HUGEPAGE 14
#endif
#ifndef MADV_COLLAPSE
#define MADV_COLLAPSE 25
#endif
/*
 * Allocate BO backing store that crosvm's GuestAccept share can actually pin.
 *
 * dma-heap / plain shmem memory is ZONE_MOVABLE; crosvm shares blobs with
 * pin_user_pages_fast(FOLL_LONGTERM), which refuses movable pages (EFAULT).
 * Instead we collapse a sealed memfd into a single order-9 (2MB) folio the same
 * way gfxstream's RingBlob pool does: fault it through a PMD-aligned mapping and
 * MADV_COLLAPSE.  The in-process collapse allocation is what gh_hugepage_reserve
 * intercepts, so the folio comes from the module's non-movable reserve pool
 * (plain MADV_HUGEPAGE + fault is NOT intercepted for shmem and stays movable).
 * The memfd itself becomes the guest-shared SHM blob; a transient udmabuf view
 * of it is imported into KGSL for GPU access (see below).
 *
 * Returns the KGSL memory id (0 on failure); *out_dmabuf gets the memfd.
 */
static uint32_t
kgsl_alloc_thp_bo(int fd, uint64_t size, uint32_t kgsl_flags, int *out_dmabuf)
{
   uint64_t map_size = ALIGN_POT(size, 0x200000); /* 2 MiB for the THP path */

   int memfd = syscall(__NR_memfd_create, "kgsl-bo",
                       MFD_CLOEXEC | MFD_ALLOW_SEALING);
   if (memfd < 0) {
      drm_err("memfd_create failed: %s", strerror(errno));
      return 0;
   }
   if (ftruncate(memfd, map_size) ||
       fcntl(memfd, F_ADD_SEALS, F_SEAL_SHRINK)) {  /* udmabuf requires it */
      drm_err("ftruncate/seal(%" PRIu64 ") failed: %s", map_size, strerror(errno));
      close(memfd);
      return 0;
   }

   /* Collapse each 2MB chunk into a reserve-pool order-9 folio before the
    * udmabuf GUP-pins it.  Reserve map_size + 2MB, carve out a PMD-aligned
    * window, map the memfd there, MADV_HUGEPAGE + fault + MADV_COLLAPSE.  The
    * folio persists in the shmem page cache after the temp mapping is torn down.
    */
   void *rsv = mmap(NULL, map_size + 0x200000, PROT_NONE,
                    MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
   if (rsv == MAP_FAILED) {
      drm_err("reserve mmap failed: %s", strerror(errno));
      close(memfd);
      return 0;
   }
   uintptr_t aligned_addr =
      ((uintptr_t)rsv + 0x200000 - 1) & ~(uintptr_t)(0x200000 - 1);
   void *aligned = mmap((void *)aligned_addr, map_size, PROT_READ | PROT_WRITE,
                        MAP_SHARED | MAP_FIXED, memfd, 0);
   if (aligned != MAP_FAILED) {
      madvise(aligned, map_size, MADV_HUGEPAGE);
      memset(aligned, 0, map_size);
      madvise(aligned, map_size, MADV_COLLAPSE);
      /* Evict our zero-fill from the (PIPT) CPU caches to PoC.  The guest maps
       * most BOs write-combine, so its writes go straight to DRAM; any clean
       * zero lines left here (from this memset or the kernel's page clearing)
       * alias those writes and are exactly what the host CPU and the
       * IO-coherent GPU keep snooping — CP then executes zeros (type-0 write
       * to reg 0 -> AHB error + opcode-0 fault, the glmark2 DEVICE LOST). */
      kgsl_cache_clean_inv(aligned, map_size);
   }
   munmap(rsv, map_size + 0x200000);

   /* Import a *transient* udmabuf view of the collapsed memfd into KGSL for GPU
    * access.  Split rationale: KGSL needs a dmabuf (useraddr import EINVALs
    * here), but crosvm must GuestAccept-share the *memfd* (SHM) not the udmabuf
    * — udmabuf VMAs are VM_PFNMAP, so crosvm's pin_user_pages_fast(FOLL_LONGTERM)
    * EFAULTs on them; a shmem memfd mapping pins fine.  Both fds reference the
    * same non-movable reserve folio, so the BO stays zero-copy.  KGSL's dma_buf
    * attachment holds a ref to the udmabuf, so its fd can close after import.
    */
   int udev = open("/dev/udmabuf", O_RDWR | O_CLOEXEC);
   if (udev < 0) {
      drm_err("open /dev/udmabuf failed: %s", strerror(errno));
      close(memfd);
      return 0;
   }
   struct udmabuf_create uc = {
      .memfd = memfd,
      .flags = UDMABUF_FLAGS_CLOEXEC,
      .offset = 0,
      .size = map_size,
   };
   int udmabuf = ioctl(udev, UDMABUF_CREATE, &uc);
   close(udev);
   if (udmabuf < 0) {
      drm_err("UDMABUF_CREATE failed: %s", strerror(errno));
      close(memfd);
      return 0;
   }

   uint32_t mem_id = kgsl_import_dmabuf(fd, udmabuf, kgsl_flags);
   close(udmabuf);  /* KGSL's dma_buf attachment keeps the pages */
   if (!mem_id) {
      close(memfd);
      return 0;
   }

   *out_dmabuf = memfd;  /* SHM handle crosvm hands to the guest */
   return mem_id;
}

static uint32_t
kgsl_alloc_arena_bo(int fd, uint64_t size, uint32_t kgsl_flags,
                    uint64_t *out_offset)
{
   uint64_t offset;
   if (!kgsl_blob_arena_alloc(size, &offset)) {
      drm_err("pre-shared blob arena exhausted (request=0x%" PRIx64 ")", size);
      return 0;
   }

   uint8_t *host_ptr = g_blob_arena.host_va + offset;
   memset(host_ptr, 0, size);
   kgsl_cache_clean_inv(host_ptr, size);

   int udev = open("/dev/udmabuf", O_RDWR | O_CLOEXEC);
   if (udev < 0) {
      drm_err("open /dev/udmabuf failed: %s", strerror(errno));
      kgsl_blob_arena_free(offset, size);
      return 0;
   }
   struct udmabuf_create uc = {
      .memfd = g_blob_arena.fd,
      .flags = UDMABUF_FLAGS_CLOEXEC,
      .offset = offset,
      .size = size,
   };
   int udmabuf = ioctl(udev, UDMABUF_CREATE, &uc);
   close(udev);
   if (udmabuf < 0) {
      drm_err("UDMABUF_CREATE(arena off=0x%" PRIx64 ") failed: %s",
              offset, strerror(errno));
      kgsl_blob_arena_free(offset, size);
      return 0;
   }

   uint32_t mem_id = kgsl_import_dmabuf(fd, udmabuf, kgsl_flags);
   close(udmabuf);
   if (!mem_id) {
      kgsl_blob_arena_free(offset, size);
      return 0;
   }

   *out_offset = offset;
   return mem_id;
}

static int
kgsl_free_gpuobj(int fd, uint32_t mem_id)
{
   struct kgsl_gpuobj_free req = { .id = mem_id };
   return kgsl_ioctl(fd, IOCTL_KGSL_GPUOBJ_FREE, &req);
}

/*
 * Import an existing sub-region [offset, offset+size) of the pre-shared arena
 * as its own KGSL mem_id, via a udmabuf window over the arena memfd.  Unlike
 * kgsl_alloc_arena_bo() this does NOT reserve the range from the arena
 * free-list and does NOT scrub it — the range is already owned & populated by
 * the exporting context; we only need a second KGSL handle so a second context
 * can bind the same pages at its own iova (cross-context dmabuf import).  The
 * The caller also retains the source allocation while the imported object is
 * alive.  This prevents source-context teardown from returning a range that is
 * still mapped by another context.
 */
static uint32_t
kgsl_import_arena_region(int fd, uint64_t offset, uint64_t size,
                         uint32_t kgsl_flags)
{
   int udev = open("/dev/udmabuf", O_RDWR | O_CLOEXEC);
   if (udev < 0) {
      drm_err("open /dev/udmabuf failed: %s", strerror(errno));
      return 0;
   }
   struct udmabuf_create uc = {
      .memfd = g_blob_arena.fd,
      .flags = UDMABUF_FLAGS_CLOEXEC,
      .offset = offset,
      .size = size,
   };
   int udmabuf = ioctl(udev, UDMABUF_CREATE, &uc);
   close(udev);
   if (udmabuf < 0) {
      drm_err("UDMABUF_CREATE(arena import off=0x%" PRIx64 ") failed: %s",
              offset, strerror(errno));
      return 0;
   }

   uint32_t mem_id = kgsl_import_dmabuf(fd, udmabuf, kgsl_flags);
   close(udmabuf);
   return mem_id;
}

/*
 * Bind (op == KGSL_GPUMEM_RANGE_OP_BIND) or unbind a child object into this
 * context's VBO at the guest-chosen iova.  This is what makes the BO visible
 * to the GPU at exactly the address the guest baked into its cmdstreams.
 */
static int
kgsl_vbo_op(struct kgsl_context *kctx, uint32_t child_id, uint64_t iova,
            uint64_t size, uint32_t op)
{
   if (!kgsl_iova_in_slice(kctx, iova, size)) {
      drm_err("iova 0x%" PRIx64 " (size 0x%" PRIx64
              ") outside ctx slice %d [0x%" PRIx64 ", 0x%" PRIx64 ")",
              iova, size, kctx->va_slice_idx, kctx->va_slice_base,
              kctx->va_slice_base + kctx->va_slice_size);
      if (!kgsl_relax_slice_checks())
         return -EINVAL;
   }

   if (size > g_va_size || iova < kctx->vbo_base ||
       iova - kctx->vbo_base > g_va_size - size) {
      drm_err("iova 0x%" PRIx64 " (size 0x%" PRIx64 ") outside VBO [0x%" PRIx64
              ", 0x%" PRIx64 ")", iova, size, kctx->vbo_base,
              kctx->vbo_base + g_va_size);
      return -EINVAL;
   }

   struct kgsl_gpumem_bind_range range = {
      .child_offset = 0,
      .target_offset = iova - kctx->vbo_base,
      .length = size,
      .child_id = child_id,
      .op = op,
   };
   struct kgsl_gpumem_bind_ranges req = {
      .ranges = (uintptr_t)&range,
      .ranges_nents = 1,
      .ranges_size = sizeof(range),
      .id = kctx->vbo_id,
      .flags = 0, /* synchronous */
      .fence_id = 0,
   };

   if (kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_GPUMEM_BIND_RANGES, &req)) {
      drm_err("BIND_RANGES(op=%u, child=%u, off=0x%" PRIx64 ") failed: %s",
              op, child_id, iova - kctx->vbo_base, strerror(errno));
      return -errno;
   }

   return 0;
}

static inline int
kgsl_vbo_bind(struct kgsl_context *kctx, struct kgsl_object *obj, uint64_t iova)
{
   int ret = kgsl_vbo_op(kctx, obj->mem_id, iova, obj->blob_size,
                         KGSL_GPUMEM_RANGE_OP_BIND);
   if (!ret)
      obj->iova = iova;
   return ret;
}

static bool
kgsl_read_retired(struct kgsl_context *kctx, uint32_t id,
                  struct kgsl_submitqueue_state *queue)
{
   struct kgsl_cmdstream_readtimestamp_ctxtid read = {
      .context_id = id, .type = KGSL_TIMESTAMP_RETIRED,
   };
   queue->retired_valid =
      kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_CMDSTREAM_READTIMESTAMP_CTXTID, &read) == 0;
   if (queue->retired_valid) {
      queue->retired_timestamp = read.timestamp;
      if (kctx->trace_submit_history &&
          !kgsl_fence_status(kctx, id, read.timestamp, 0))
         kgsl_submit_history_retire(kctx, id, queue->generation, read.timestamp);
   } else if (kctx->trace_submit_history && queue->outstanding) {
      /* An uncertain retirement horizon cannot bound a diagnostic backlog.
       * Preserve existing evidence and stop recording, without losing the
       * device or changing whether a subsequent GPU submission is accepted. */
      kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
         .event = "retire_query_failed", .queue_id = id,
         .timestamp = queue->last_timestamp, .error = errno ? errno : EIO,
         .dump = true,
      });
   }
   return queue->retired_valid;
}

static bool
kgsl_queue_retired(struct kgsl_context *kctx, uint32_t id,
                   struct kgsl_submitqueue_state *queue, unsigned wait_ms)
{
   if (!queue->outstanding)
      return true;

   if (kgsl_read_retired(kctx, id, queue) &&
       (int32_t)(queue->retired_timestamp - queue->last_timestamp) >= 0) {
      queue->outstanding = false;
      return true;
   }
   if (wait_ms) {
      struct kgsl_device_waittimestamp_ctxtid wait = {
         .context_id = id, .timestamp = queue->last_timestamp, .timeout = wait_ms,
      };
      if (kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_DEVICE_WAITTIMESTAMP_CTXTID, &wait) == 0) {
         queue->outstanding = false;
         return true;
      }
   }
   return false;
}

static bool
kgsl_submissions_retired(struct kgsl_context *kctx, bool drain)
{
   if (kctx->slice_reclaim_uncertain)
      return false;

   /* The hostcall thread may wait briefly during context teardown, never on normal frees. */
   struct timespec now = {0};
   if (drain)
      clock_gettime(CLOCK_MONOTONIC, &now);
   const int64_t deadline = (int64_t)now.tv_sec * NSEC_PER_SEC + now.tv_nsec + 250000000;
   hash_table_foreach(kctx->submitqueues, entry) {
      struct kgsl_submitqueue_state *queue = entry->data;
      if (drain)
         clock_gettime(CLOCK_MONOTONIC, &now);
      const int64_t remaining = drain
         ? deadline - ((int64_t)now.tv_sec * NSEC_PER_SEC + now.tv_nsec) : 0;
      const unsigned wait_ms = remaining > 0 ? (remaining + 999999) / 1000000 : 0;
      if (!kgsl_queue_retired(kctx, (uintptr_t)entry->key, queue, wait_ms))
         return false;
   }
   return true;
}

/* Stitch a paged-arena BO's scattered runs to its contiguous iova with a
 * single multi-entry BIND_RANGES against the arena child. */
static int
kgsl_vbo_bind_runs(struct kgsl_context *kctx, struct kgsl_object *obj,
                   uint64_t iova)
{
   if (!kgsl_iova_in_slice(kctx, iova, obj->blob_size)) {
      drm_err("paged BO iova 0x%" PRIx64 " (size 0x%" PRIx64
              ") outside ctx slice %d [0x%" PRIx64 ", 0x%" PRIx64 ")",
              iova, obj->blob_size, kctx->va_slice_idx, kctx->va_slice_base,
              kctx->va_slice_base + kctx->va_slice_size);
      if (!kgsl_relax_slice_checks())
         return -EINVAL;
   }

   if (obj->blob_size > g_va_size || iova < kctx->vbo_base ||
       iova - kctx->vbo_base > g_va_size - obj->blob_size) {
      drm_err("iova 0x%" PRIx64 " (size 0x%" PRIx64 ") outside VBO", iova,
              obj->blob_size);
      return -EINVAL;
   }

   struct kgsl_gpumem_bind_range *ranges =
      calloc(obj->nr_runs, sizeof(*ranges));
   if (!ranges)
      return -ENOMEM;

   uint64_t off = 0;
   for (uint32_t i = 0; i < obj->nr_runs; i++) {
      ranges[i] = (struct kgsl_gpumem_bind_range) {
         .child_offset = obj->runs[i].arena_off,
         .target_offset = (iova + off) - kctx->vbo_base,
         .length = obj->runs[i].len,
         .child_id = kctx->arena->mem_id,
         .op = KGSL_GPUMEM_RANGE_OP_BIND,
      };
      off += obj->runs[i].len;
   }

   struct kgsl_gpumem_bind_ranges req = {
      .ranges = (uintptr_t)ranges,
      .ranges_nents = obj->nr_runs,
      .ranges_size = sizeof(*ranges),
      .id = kctx->vbo_id,
      .flags = 0, /* synchronous */
   };

   int ret = kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_GPUMEM_BIND_RANGES, &req);
   free(ranges);
   if (ret) {
      drm_err("BIND_RANGES(%u runs @ 0x%" PRIx64 ") failed: %s", obj->nr_runs,
              iova, strerror(errno));
      return -errno;
   }
   return 0;
}

/*
 * ---------------------------------------------------------------------------
 * Object lifecycle
 * ---------------------------------------------------------------------------
 */

static struct kgsl_object *
kgsl_object_create(uint32_t mem_id, int dmabuf_fd, uint32_t flags,
                   uint64_t size, uint64_t blob_size)
{
   struct kgsl_object *obj = calloc(1, sizeof(*obj));
   if (!obj)
      return NULL;

   obj->diagnostic_generation = __atomic_add_fetch(&g_kgsl_object_generation, 1, __ATOMIC_RELAXED);
   obj->base.handle = mem_id; /* mirror for symmetry with msm's gem handle */
   obj->base.size = size;
   obj->mem_id = mem_id;
   obj->dmabuf_fd = dmabuf_fd;
   obj->flags = flags;
   obj->blob_size = blob_size;

   return obj;
}

static struct kgsl_object *
kgsl_object_from_res_id(struct kgsl_context *kctx, uint32_t res_id)
{
   struct drm_object *dobj = drm_context_get_object_from_res_id(&kctx->base, res_id);
   return dobj ? to_kgsl_object(dobj) : NULL;
}

static struct kgsl_object *
kgsl_object_from_blob_id(struct kgsl_context *kctx, uint64_t blob_id)
{
   struct drm_object *dobj =
      drm_context_retrieve_object_from_blob_id(&kctx->base, blob_id);
   return dobj ? to_kgsl_object(dobj) : NULL;
}

static bool
kgsl_native_retirement_trusted(const struct kgsl_context *kctx)
{
   return !kctx->slice_reclaim_uncertain &&
          !__atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE);
}

static pthread_mutex_t g_native_quarantine_lock = PTHREAD_MUTEX_INITIALIZER;
static struct kgsl_object *g_native_quarantine;

static void
kgsl_native_quarantine(struct kgsl_context *kctx, struct kgsl_object *obj)
{
   /* Keep the native KGSL ID and DMA-BUF owned until daemon exit if an
    * outstanding GPU reference cannot be ruled out. The keeper FD preserves
    * the process's KGSL namespace after the context's own FD is closed. */
   free(obj->system_page_heads);
   obj->system_page_heads = NULL;
   free(obj->native_waits);
   obj->native_waits = NULL;
   pthread_mutex_lock(&g_native_quarantine_lock);
   obj->native_next = g_native_quarantine;
   g_native_quarantine = obj;
   pthread_mutex_unlock(&g_native_quarantine_lock);

   drm_err("YUDI_KGSL_NATIVE_RETAINED slice=%d id=%u bytes=%" PRIu64,
           kctx->va_slice_idx, obj->mem_id, obj->blob_size);
}

static bool
kgsl_native_destroy_object(struct kgsl_context *kctx, struct kgsl_object *obj)
{
   if (kgsl_free_gpuobj(kctx->base.fd, obj->mem_id)) {
      kgsl_native_quarantine(kctx, obj);
      return false;
   }
   if (obj->map)
      munmap(obj->map, obj->blob_size);
   close(obj->dmabuf_fd);
   free(obj->system_page_heads);
   free(obj->native_waits);
   free(obj);
   return true;
}

static bool
kgsl_native_waits_retired(struct kgsl_context *kctx, const struct kgsl_object *obj)
{
   for (unsigned i = 0; i < obj->native_wait_count; i++) {
      const struct kgsl_native_wait *wait = &obj->native_waits[i];
      const struct hash_entry *entry = _mesa_hash_table_search(
         kctx->submitqueues, (void *)(uintptr_t)wait->queue_id);
      const struct kgsl_submitqueue_state *queue = entry ? entry->data : NULL;

      /* A removed/recycled queue is safe only while retirement is trusted:
       * closing a queue with outstanding work permanently clears that trust. */
      if (queue && queue->generation == wait->queue_generation &&
          queue->outstanding &&
          (!queue->retired_valid ||
           (int32_t)(queue->retired_timestamp - wait->timestamp) < 0))
         return false;
   }
   return true;
}

static uint64_t
kgsl_native_reap(struct kgsl_context *kctx, bool teardown_retired)
{
   if (!kctx->native_pending)
      return 0;
   uint64_t released = 0;

   if (!teardown_retired && kgsl_native_retirement_trusted(kctx)) {
      hash_table_foreach(kctx->submitqueues, entry) {
         struct kgsl_submitqueue_state *queue = entry->data;
         kgsl_queue_retired(kctx, (uintptr_t)entry->key, queue, 0);
      }
   }

   struct kgsl_object **next = &kctx->native_pending;
   while (*next) {
      struct kgsl_object *obj = *next;
      const bool trusted = kgsl_native_retirement_trusted(kctx);
      if (trusted && !teardown_retired && !kgsl_native_waits_retired(kctx, obj)) {
         next = &obj->native_next;
         continue;
      }

      *next = obj->native_next;
      if (trusted) {
         const uint64_t bytes = obj->blob_size;
         if (kgsl_native_destroy_object(kctx, obj))
            released += bytes;
      } else {
         kgsl_native_quarantine(kctx, obj);
      }
   }
   return released;
}

static void
kgsl_native_release_object(struct kgsl_context *kctx, struct kgsl_object *obj)
{
   if (!kgsl_native_retirement_trusted(kctx)) {
      kgsl_native_quarantine(kctx, obj);
      return;
   }

   /* Snapshot submission tails at close. Later submissions on the same
    * queues must not postpone this BO's retirement or recycle its VA early. */
   unsigned count = 0;
   hash_table_foreach(kctx->submitqueues, entry) {
      const struct kgsl_submitqueue_state *queue = entry->data;
      count += queue->outstanding;
   }
   if (!count || kctx->native_teardown_retired) {
      kgsl_native_destroy_object(kctx, obj);
      return;
   }
   obj->native_waits = calloc(count, sizeof(*obj->native_waits));
   if (!obj->native_waits) {
      kgsl_native_quarantine(kctx, obj);
      return;
   }
   hash_table_foreach(kctx->submitqueues, entry) {
      const struct kgsl_submitqueue_state *queue = entry->data;
      if (queue->outstanding)
         obj->native_waits[obj->native_wait_count++] = (struct kgsl_native_wait){
            .queue_id = (uintptr_t)entry->key,
            .queue_generation = queue->generation,
            .timestamp = queue->last_timestamp,
         };
   }
   obj->native_next = kctx->native_pending;
   kctx->native_pending = obj;
}

static void
kgsl_renderer_free_object(struct drm_context *dctx, struct drm_object *dobj)
{
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct kgsl_object *obj = to_kgsl_object(dobj);

   obj->sealed_ib_length = 0;
   free(obj->system_page_heads);
   obj->system_page_heads = NULL;
   if (obj->native_bo) {
      kgsl_native_release_object(kctx, obj);
      kgsl_native_reap(kctx, kctx->native_teardown_retired);
      return;
   }

   /* A VBO binding keeps its own reference to the child even after GPUOBJ_FREE.
    * Reclaim confirmed-idle XnuDrm BOs. The context teardown collects bindings
    * still needed by in-flight work or an earlier GEM_SET_IOVA. */
   if (kctx->fki_pages && !kctx->slice_unbound && !kgsl_relax_slice_checks() &&
       obj->mem_id && obj->iova && obj->blob_size >= (16ull << 20) &&
       kgsl_submissions_retired(kctx, false)) {
      const int err = kgsl_vbo_op(kctx, obj->mem_id, obj->iova, obj->blob_size,
                                  KGSL_GPUMEM_RANGE_OP_UNBIND);
      if (!err) {
         drm_dbg("YUDI_KGSL_BO_UNBOUND ctx-slice=%d child=%u size=%" PRIu64,
                 kctx->va_slice_idx, obj->mem_id, obj->blob_size);
         obj->iova = 0;
      }
   }

   /* Paged arena BO: bookkeeping + the stitched host view only. */
   if (!obj->mem_id) {
      if (obj->map)
         munmap(obj->map, obj->blob_size);
      free(obj->runs);
      free(obj);
      return;
   }

   if (obj == kctx->arena)
      kctx->arena = NULL;

   if (obj->arena_backed) {
      kgsl_free_gpuobj(dctx->fd, obj->mem_id);
      kgsl_blob_arena_free(obj->arena_offset, obj->blob_size);
      free(obj);
      return;
   }

   /* obj->map aliases host_map for our memfd BOs -- only free a distinct one. */
   if (obj->map && obj->map != obj->host_map)
      munmap(obj->map, obj->blob_size);

   kgsl_free_gpuobj(dctx->fd, obj->mem_id); /* releases the useraddr pin first */

   if (obj->host_map)
      munmap(obj->host_map, obj->host_map_size);
   if (obj->dmabuf_fd >= 0)
      close(obj->dmabuf_fd);

   free(obj);
}

/*
 * ---------------------------------------------------------------------------
 * msm ccmd handlers -> KGSL
 * ---------------------------------------------------------------------------
 */

static void *
kgsl_ctx_rsp(struct kgsl_context *kctx, const struct vdrm_ccmd_req *hdr, size_t len)
{
   return drm_context_rsp(&kctx->base, hdr, len);
}

static int
kgsl_ccmd_nop(UNUSED struct drm_context *dctx, UNUSED struct vdrm_ccmd_req *hdr)
{
   return 0;
}

/* Map an MSM_PARAM_* to the value the guest expects, from cached KGSL props. */
static uint64_t
kgsl_msm_param(struct kgsl_context *kctx, uint32_t param)
{
   switch (param) {
   case MSM_PARAM_GPU_ID:      return g_gpu_id;
   case MSM_PARAM_CHIP_ID:     return g_chip_id;
   case MSM_PARAM_GMEM_SIZE:   return g_gmem_size;
   case MSM_PARAM_GMEM_BASE:   return g_gmem_base;
   case MSM_PARAM_VA_START:    return kctx->va_slice_base;
   case MSM_PARAM_VA_SIZE:     return kctx->va_slice_size;
   case YUDI_MSM_PARAM_NATIVE_BO:
   case YUDI_MSM_PARAM_NATIVE_BO_READONLY:
   case YUDI_MSM_PARAM_NATIVE_BO_HOST_ONLY:
      return kctx->native_bos;
   case YUDI_MSM_PARAM_GROUP_WAIT_MIN:
      return kgsl_group_wait_min(kctx);
   case MSM_PARAM_PRIORITIES:  return g_nr_timelines; /* == MSM_PARAM_NR_RINGS */
   case MSM_PARAM_HIGHEST_BANK_BIT: return g_highest_bank_bit;
   case MSM_PARAM_UCHE_TRAP_BASE:   return g_uche_trap_base;
   case MSM_PARAM_TIMESTAMP: {
      /* Best-effort GPU timestamp; not all guests query this. */
      return 0;
   }
   case MSM_PARAM_FAULTS:      return __atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE);
   default:
      drm_dbg("unhandled MSM_PARAM %u", param);
      return 0;
   }
}

static int
kgsl_drawctxt_create(struct kgsl_context *kctx, UNUSED uint32_t prio, uint32_t *out_id)
{
   /* Mirror the flags turnip's own KGSL backend uses (proven on this device);
    * the guest submits its own fence seqno (MSM_SUBMIT_FENCE_SN_IN), so add
    * USER_GENERATED_TS so KGSL takes the timestamp from us.  Adding TYPE_VK /
    * PER_CONTEXT_TS / a priority band made DRAWCTXT_CREATE return EINVAL.
    */
   struct kgsl_drawctxt_create req = {
      .flags = KGSL_CONTEXT_SAVE_GMEM |
               KGSL_CONTEXT_NO_GMEM_ALLOC |
               KGSL_CONTEXT_PREAMBLE |
               KGSL_CONTEXT_USER_GENERATED_TS,
   };

   const char *preempt = getenv("YUDI_KGSL_PREEMPT_STYLE");
   const bool ringbuffer = kctx->fki_pages && preempt && !strcmp(preempt, "ringbuffer");
   if (ringbuffer)
      req.flags |= KGSL_CONTEXT_PREEMPT_STYLE_RINGBUFFER << KGSL_CONTEXT_PREEMPT_STYLE_SHIFT;

   if (kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_DRAWCTXT_CREATE, &req)) {
      const int error = errno;
      drm_err("DRAWCTXT_CREATE failed (preempt=%s): %s",
              ringbuffer ? "ringbuffer" : "default", strerror(error));
      return -error;
   }
   if (ringbuffer)
      drm_log("YUDI_KGSL_CONTEXT id=%u preempt_style=%u", req.drawctxt_id,
              (req.flags & KGSL_CONTEXT_PREEMPT_STYLE_MASK) >> KGSL_CONTEXT_PREEMPT_STYLE_SHIFT);

   *out_id = req.drawctxt_id;
   return 0;
}

static void
kgsl_drawctxt_destroy(struct kgsl_context *kctx, uint32_t drawctxt_id)
{
   struct kgsl_drawctxt_destroy req = { .drawctxt_id = drawctxt_id };
   kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_DRAWCTXT_DESTROY, &req);
}

/*
 * IOCTL_SIMPLE forwards a small allow-list of drm/msm ioctls.  On a real msm
 * host these hit the kernel directly; here we emulate them against KGSL.
 */
static int
kgsl_ccmd_ioctl_simple(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_ioctl_simple_req *req = to_msm_ccmd_ioctl_simple_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   unsigned payload_len = _IOC_SIZE(req->cmd);
   size_t req_len = size_add(sizeof(*req), payload_len);

   if (hdr->len != req_len) {
      drm_err("%u != %zu", hdr->len, req_len);
      return -EINVAL;
   }
   if (payload_len > 128) {
      drm_err("invalid ioctl payload length: %u", payload_len);
      return -EINVAL;
   }

   unsigned iocnr = _IOC_NR(req->cmd) - DRM_COMMAND_BASE;

   struct msm_ccmd_ioctl_simple_rsp *rsp;
   size_t rsp_len = sizeof(*rsp);
   if (req->cmd & IOC_OUT)
      rsp_len = size_add(rsp_len, payload_len);

   rsp = kgsl_ctx_rsp(kctx, hdr, rsp_len);
   if (!rsp)
      return -ENOMEM;

   /* Copy payload so we can write outputs back for IOC_OUT ioctls. */
   char payload[payload_len];
   memcpy(payload, req->payload, payload_len);

   switch (iocnr) {
   case DRM_MSM_GET_PARAM: {
      struct drm_msm_param *p = (void *)payload;
      p->value = kgsl_msm_param(kctx, p->param);
      rsp->ret = 0;
      break;
   }
   case DRM_MSM_SET_PARAM:
      /* comm/cmdline debug params -- accept and ignore. */
      rsp->ret = 0;
      break;
   case DRM_MSM_SUBMITQUEUE_NEW: {
      struct drm_msm_submitqueue *q = (void *)payload;
      struct kgsl_submitqueue_state *queue = calloc(1, sizeof(*queue));
      if (!queue) {
         rsp->ret = -ENOMEM;
         break;
      }
      uint32_t id;
      rsp->ret = kgsl_drawctxt_create(kctx, q->prio, &id);
      if (!rsp->ret) {
         queue->generation = ++kctx->queue_generation;
         queue->ring_idx = MIN2(q->prio, g_nr_timelines - 1) + 1;
         if (!_mesa_hash_table_insert(kctx->submitqueues, (void *)(uintptr_t)id, queue)) {
            kgsl_drawctxt_destroy(kctx, id);
            rsp->ret = -ENOMEM;
         } else {
            q->id = id;
            break;
         }
      }
      free(queue);
      break;
   }
   case DRM_MSM_SUBMITQUEUE_CLOSE: {
      uint32_t id = *(uint32_t *)payload;
      struct hash_entry *entry =
         _mesa_hash_table_search(kctx->submitqueues, (void *)(uintptr_t)id);
      if (entry) {
         struct kgsl_submitqueue_state *queue = entry->data;
         if ((kctx->fki_pages || kctx->trace_submit_history) &&
             !kgsl_queue_retired(kctx, id, queue, 0)) {
            if (kctx->fki_pages)
               kctx->slice_reclaim_uncertain = true;
            kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
               .event = "queue_close_pending", .queue_id = id,
               .timestamp = queue->last_timestamp, .error = EINPROGRESS, .dump = true,
            });
         }
         free(queue);
         _mesa_hash_table_remove(kctx->submitqueues, entry);
      }
      kgsl_drawctxt_destroy(kctx, id);
      kgsl_native_reap(kctx, false);
      rsp->ret = 0;
      break;
   }
   default:
      drm_err("unsupported IOCTL_SIMPLE: %08x (nr %u)", req->cmd, iocnr);
      rsp->ret = -EINVAL;
      break;
   }

   if (req->cmd & IOC_OUT)
      memcpy(rsp->payload, payload, payload_len);

   return 0;
}

static int
kgsl_host_only_alloc_dmabuf(struct kgsl_context *kctx, size_t size)
{
   /* This fd is mapped only by Linux for GEM_UPLOAD and by KGSL for the GPU.
    * The XNU CPU cannot map it, so its pages need no guest-sized groups. */
   const uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
   int heap_fd = open("/dev/dma_heap/system", O_RDONLY | O_CLOEXEC);
   int dmabuf_fd = -1;
   int error = 0;
   if (heap_fd < 0) {
      error = errno;
   } else {
      dmabuf_fd = kgsl_dma_heap_alloc(heap_fd, size);
      error = dmabuf_fd < 0 ? errno : 0;
      close(heap_fd);
   }
   kgsl_trace_alloc("host-only:/dev/dma_heap/system", size, start, error);
   return dmabuf_fd;
}

static void
kgsl_trace_blob_alloc_failure(struct kgsl_context *kctx,
                            const struct msm_ccmd_gem_new_req *req, uint64_t size)
{
   if (!kctx->trace_alloc)
      return;
   drm_err("YUDI_KGSL_BLOB_ALLOC_FAILED slice=%d blob=%" PRIu64 " requested=%" PRIu64
           " bytes=%" PRIu64 " flags=%#x", kctx->va_slice_idx, (uint64_t)req->blob_id,
           (uint64_t)req->size, size, req->flags);
}

static int
kgsl_gem_new_native(struct kgsl_context *kctx, const struct vdrm_ccmd_req *hdr,
                    const struct msm_ccmd_gem_new_req *req)
{
   struct drm_context *dctx = &kctx->base;
   const uint32_t allowed_flags = YUDI_MSM_BO_NATIVE | YUDI_MSM_BO_NATIVE_HOST_ONLY |
                                  YUDI_MSM_BO_GROUP_YIELD | YUDI_MSM_BO_GROUP_TRY |
                                  MSM_BO_CACHED | MSM_BO_CACHED_COHERENT |
                                  MSM_BO_GPU_READONLY;
   const bool host_only = req->flags & YUDI_MSM_BO_NATIVE_HOST_ONLY;
   const enum kgsl_group_alloc_mode mode = kgsl_group_mode(req->flags);
   if (!kctx->native_bos)
      return -EOPNOTSUPP;
   if (!kgsl_native_retirement_trusted(kctx))
      return -EIO;
   if (hdr->len != sizeof(*req) || hdr->rsp_off || req->iova || !req->size ||
       (req->flags & ~allowed_flags) || (req->size & (FKI_GUEST_PAGE_SIZE - 1)) ||
       (host_only && (!(req->flags & MSM_BO_GPU_READONLY) || mode != KGSL_GROUP_LEGACY)) ||
       !drm_context_blob_id_valid(dctx, req->blob_id))
      return -EINVAL;

   struct kgsl_native_bo_rsp *rsp = kgsl_ctx_rsp(kctx, hdr, sizeof(*rsp));
   if (!rsp)
      return -ENOMEM;

   kgsl_native_reap(kctx, false);
   uint64_t *system_page_heads = NULL;
   int dmabuf_fd = host_only ? kgsl_host_only_alloc_dmabuf(kctx, req->size)
                            : kgsl_fki_alloc_dmabuf(kctx, req->size, &system_page_heads, mode);
   if (!host_only && dmabuf_fd == -EAGAIN)
      return -EAGAIN;
   if (dmabuf_fd < 0) {
      kgsl_trace_blob_alloc_failure(kctx, req, req->size);
      return -ENOMEM;
   }

   uint32_t flags = req->flags & ~(YUDI_MSM_BO_NATIVE | YUDI_MSM_BO_NATIVE_HOST_ONLY |
                                   YUDI_MSM_BO_GROUP_YIELD | YUDI_MSM_BO_GROUP_TRY);
   uint32_t kgsl_flags = KGSL_MEMFLAGS_IOCOHERENT |
                         (YUDI_NATIVE_BO_ALIGN_SHIFT << KGSL_MEMALIGN_SHIFT);
   if (flags & MSM_BO_GPU_READONLY)
      kgsl_flags |= KGSL_MEMFLAGS_GPUREADONLY;
   if (flags & (MSM_BO_CACHED | MSM_BO_CACHED_COHERENT))
      kgsl_flags |= KGSL_CACHEMODE_WRITEBACK << KGSL_CACHEMODE_SHIFT;
   else
      kgsl_flags |= KGSL_CACHEMODE_WRITECOMBINE << KGSL_CACHEMODE_SHIFT;

   struct kgsl_object *obj =
      kgsl_object_create(0, dmabuf_fd, flags, req->size, req->size);
   if (!obj) {
      free(system_page_heads);
      close(dmabuf_fd);
      return -ENOMEM;
   }

   obj->mem_id = kgsl_import_dmabuf(dctx->fd, dmabuf_fd, kgsl_flags);
   if (!obj->mem_id) {
      free(system_page_heads);
      close(dmabuf_fd);
      free(obj);
      return -ENOMEM;
   }
   obj->system_page_heads = system_page_heads;
   obj->base.handle = obj->mem_id;
   struct kgsl_gpuobj_info info = { .id = obj->mem_id };
   int ret = kgsl_ioctl(dctx->fd, IOCTL_KGSL_GPUOBJ_INFO, &info) ? -errno : 0;
   if (!ret && (flags & MSM_BO_GPU_READONLY) && !(info.flags & KGSL_MEMFLAGS_GPUREADONLY)) {
      drm_err("YUDI_KGSL_NATIVE_READONLY_MISSING id=%u", obj->mem_id);
      ret = -EOPNOTSUPP;
   }
   const uint64_t va_limit = 1ull << 48;
   if (!ret && (!info.gpuaddr || info.size < obj->blob_size ||
                info.gpuaddr >= va_limit || obj->blob_size > va_limit - info.gpuaddr ||
                (info.gpuaddr & (FKI_GUEST_PAGE_SIZE - 1)) ||
                (info.gpuaddr < g_va_start + g_va_size &&
                 g_va_start < info.gpuaddr + obj->blob_size)))
      ret = -EOPNOTSUPP;
   if (ret) {
      drm_err("YUDI_KGSL_NATIVE_REJECT id=%u iova=0x%" PRIx64 " size=%" PRIu64
              " error=%d", obj->mem_id, (uint64_t)info.gpuaddr,
              (uint64_t)info.size, ret);
      kgsl_native_destroy_object(kctx, obj);
      return ret;
   }

   obj->iova = info.gpuaddr;
   obj->native_bo = true;
   obj->host_only = host_only;
   obj->base.blob_id = req->blob_id;
   if (!_mesa_hash_table_insert(dctx->blob_table, (void *)(uintptr_t)req->blob_id, obj)) {
      kgsl_native_destroy_object(kctx, obj);
      return -ENOMEM;
   }
   rsp->ret = 0;
   rsp->iova = obj->iova;

   if ((flags & MSM_BO_GPU_READONLY) && kctx->trace_alloc)
      drm_log("YUDI_KGSL_NATIVE_READONLY slice=%d blob=%u id=%u iova=0x%" PRIx64,
              kctx->va_slice_idx, req->blob_id, obj->mem_id, obj->iova);
   if (!kctx->native_first_alloc_logged) {
      kctx->native_first_alloc_logged = true;
      drm_log("YUDI_KGSL_NATIVE_FIRST slice=%d id=%u iova=0x%" PRIx64 " bytes=%" PRIu64,
              kctx->va_slice_idx, obj->mem_id, obj->iova, obj->blob_size);
   }
   drm_dbg("YUDI_KGSL_NATIVE_BO slice=%d blob=%u id=%u iova=0x%" PRIx64
           " bytes=%" PRIu64, kctx->va_slice_idx, req->blob_id, obj->mem_id,
           obj->iova, obj->blob_size);
   return 0;
}

static int
kgsl_ccmd_gem_new(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_gem_new_req *req = to_msm_ccmd_gem_new_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   const uint32_t group_flags = YUDI_MSM_BO_GROUP_YIELD | YUDI_MSM_BO_GROUP_TRY;
   if ((req->flags & group_flags) == group_flags)
      return -EINVAL;
   if (req->flags & YUDI_MSM_BO_NATIVE)
      return kgsl_gem_new_native(kctx, hdr, req);
   if (req->flags & YUDI_MSM_BO_NATIVE_HOST_ONLY)
      return -EINVAL;
   const enum kgsl_group_alloc_mode mode = kgsl_group_mode(req->flags);
   if (mode != KGSL_GROUP_LEGACY &&
       (!kctx->fki_pages || !kctx->dma_heap_backing || !req->iova || hdr->len != sizeof(*req)))
      return -EINVAL;

   uint64_t blob_size = ALIGN_POT(req->size, getpagesize());
   int ret = 0;

   if (!drm_context_blob_id_valid(dctx, req->blob_id)) {
      drm_err("Invalid blob_id %u", req->blob_id);
      ret = -EINVAL;
      goto out_error;
   }

   /* Arena v2 (see ARENA_V2_PLAN.md and msm_proto.h):
    *  - iova == 0                  -> arena blessing (allocate the page pool)
    *  - trailing run list present  -> paged arena BO (stitch runs, bookkeeping)
    *  - otherwise                  -> full legacy per-BO path
    */
   const bool is_arena = req->iova == 0;

   uint32_t nr_runs = 0;
   const struct msm_gem_new_run *runs = NULL;
   if (hdr->len > sizeof(*req)) {
      if (hdr->len < sizeof(*req) + 2 * sizeof(uint32_t)) {
         drm_err("malformed gem_new run list");
         ret = -EINVAL;
         goto out_error;
      }
      const uint32_t *tail = (const uint32_t *)((const uint8_t *)req + sizeof(*req));
      nr_runs = tail[0];
      runs = (const struct msm_gem_new_run *)(tail + 2);
      if (hdr->len <
          sizeof(*req) + 2 * sizeof(uint32_t) + (uint64_t)nr_runs * sizeof(*runs)) {
         drm_err("gem_new run list overflows ccmd (nr_runs=%u)", nr_runs);
         ret = -EINVAL;
         goto out_error;
      }
   }

   /* Paged arena BO: validate the runs, stitch them to the contiguous guest
    * iova with one multi-entry BIND_RANGES against the arena child, and keep
    * only bookkeeping.  No memfd, no import, no GuestAccept share.
    */
   if (nr_runs && !is_arena) {
      if (!kctx->arena) {
         drm_err("run-list gem_new before arena blessing");
         ret = -EINVAL;
         goto out_error;
      }
      uint64_t total = 0;
      for (uint32_t i = 0; i < nr_runs; i++) {
         if (!runs[i].len || (runs[i].arena_off | runs[i].len) & (getpagesize() - 1) ||
             runs[i].arena_off + runs[i].len > kctx->arena->blob_size) {
            drm_err("bad arena run %u: off=0x%" PRIx64 " len=0x%" PRIx64,
                    i, runs[i].arena_off, runs[i].len);
            ret = -EINVAL;
            goto out_error;
         }
         total += runs[i].len;
      }
      if (total < blob_size) {
         drm_err("runs cover 0x%" PRIx64 " < blob 0x%" PRIx64, total, blob_size);
         ret = -EINVAL;
         goto out_error;
      }

      struct kgsl_object *obj =
         kgsl_object_create(0 /* no own kgsl object */, -1, req->flags,
                            req->size, blob_size);
      if (!obj) {
         ret = -ENOMEM;
         goto out_error;
      }
      obj->runs = malloc(nr_runs * sizeof(*obj->runs));
      if (!obj->runs) {
         free(obj);
         ret = -ENOMEM;
         goto out_error;
      }
      memcpy(obj->runs, runs, nr_runs * sizeof(*obj->runs));
      obj->nr_runs = nr_runs;
      obj->is_shm = true;

      ret = kgsl_vbo_bind_runs(kctx, obj, req->iova);
      if (ret) {
         free(obj->runs);
         free(obj);
         goto out_error;
      }
      obj->iova = req->iova;
      drm_context_object_set_blob_id(dctx, &obj->base, req->blob_id);
      return 0;
   }

   /* Map msm cache flags to KGSL import flags.
    *
    * Every BO is imported IO-coherent regardless of the guest's cache mode:
    * the guest CPU writes BOs through its own stage-1 mapping (often cached)
    * and nobody on this path issues KGSL cache-maintenance ops (real turnip's
    * tu_knl_kgsl does its own GPUOBJ_SYNC; the vdrm guest cannot).  A
    * non-snooping GPU read then sees stale DRAM — deterministic smashed
    * geometry on the desktop.  Adreno 830 supports full IO coherency, so let
    * the GPU snoop the (shared) CPU caches instead.
    */
   uint32_t kgsl_flags = KGSL_MEMFLAGS_IOCOHERENT;
   if (req->flags & (MSM_BO_CACHED_COHERENT | MSM_BO_CACHED))
      kgsl_flags |= KGSL_CACHEMODE_WRITEBACK << KGSL_CACHEMODE_SHIFT;
   else
      kgsl_flags |= KGSL_CACHEMODE_WRITECOMBINE << KGSL_CACHEMODE_SHIFT;

   /* Prefer the boot-time pre-shared memfd. When configured, exhaustion is a hard failure: mixing
    * arena and per-blob backing would require a second guest allocation protocol. */
   int dmabuf_fd = -1;  /* actually the memfd backing the SHM blob */
   uint64_t *system_page_heads = NULL;
   uint64_t arena_offset = 0;
   bool arena_enabled = !kctx->fki_pages && kgsl_blob_arena_init();
   const bool use_dma_heap = !arena_enabled && kctx->dma_heap_backing;
   uint32_t mem_id;
   if (use_dma_heap) {
      if (kctx->fki_pages) {
         dmabuf_fd = kgsl_fki_alloc_dmabuf(kctx, blob_size, &system_page_heads, mode);
         if (dmabuf_fd == -EAGAIN)
            return -EAGAIN;
      } else {
         uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
         dmabuf_fd = kgsl_dma_heap_alloc(kctx->dma_heap_fd, blob_size);
         kgsl_trace_alloc("system", blob_size, start, dmabuf_fd < 0 ? errno : 0);
      }
      if (dmabuf_fd < 0) {
         kgsl_trace_blob_alloc_failure(kctx, req, blob_size);
         ret = -ENOMEM;
         goto out_error;
      }

      mem_id = kgsl_import_dmabuf(dctx->fd, dmabuf_fd, kgsl_flags);
      if (!mem_id)
         close(dmabuf_fd);
   } else if (arena_enabled) {
      mem_id = kgsl_alloc_arena_bo(dctx->fd, blob_size, kgsl_flags, &arena_offset);
   } else {
      mem_id = kgsl_alloc_thp_bo(dctx->fd, blob_size, kgsl_flags, &dmabuf_fd);
   }
   if (!mem_id) {
      free(system_page_heads);
      ret = -ENOMEM;
      goto out_error;
   }

   struct kgsl_object *obj =
      kgsl_object_create(mem_id, dmabuf_fd, req->flags & ~group_flags, req->size, blob_size);
   if (!obj) {
      free(system_page_heads);
      kgsl_free_gpuobj(dctx->fd, mem_id);
      if (arena_enabled)
         kgsl_blob_arena_free(arena_offset, blob_size);
      else
         close(dmabuf_fd);
      ret = -ENOMEM;
      goto out_error;
   }
   obj->system_page_heads = system_page_heads;
   obj->is_shm = !use_dma_heap;
   obj->arena_backed = arena_enabled;
   obj->arena_offset = arena_offset;

   /* The arena is a pure page pool: it has no GPU VA of its own; its pages
    * reach the GPU through per-BO run stitching. */
   if (!is_arena) {
      ret = kgsl_vbo_bind(kctx, obj, req->iova);
      if (ret) {
         kgsl_renderer_free_object(dctx, &obj->base);
         goto out_error;
      }
   }

   drm_context_object_set_blob_id(dctx, &obj->base, req->blob_id);

   if (is_arena) {
      kctx->arena = obj;
      drm_log("ARENA blessed: pool=0x%" PRIx64 " bytes mem_id=%u", blob_size,
              mem_id);
   }

   drm_dbg("obj=%p blob_id=%u mem_id=%u iova=0x%" PRIx64 " size=0x%" PRIx64,
           (void *)obj, req->blob_id, mem_id, req->iova, blob_size);

   return 0;

out_error:
   /* XnuDrm CREATE_BLOB returns this refusal to the calling guest. Treating
    * a synchronous allocation shortage as an asynchronous GPU fault poisons
    * the context even when the guest handles or retries the failed request. */
   if (kctx->fki_pages && ret == -ENOMEM) {
      drm_log("YUDI_KGSL_SYNCHRONOUS_BO_ENOMEM bytes=%" PRIu64 " blob=%u",
              req->size, req->blob_id);
   } else if (kctx->shmem) {
      kctx->shmem->async_error++;
   }
   return ret;
}

/*
 * GEM_SET_IOVA: (re)bind an existing object at a new iova, or unbind when the
 * guest passes iova == 0 (releasing an imported BO's address).
 */
static int
kgsl_ccmd_gem_set_iova(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_gem_set_iova_req *req = to_msm_ccmd_gem_set_iova_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct kgsl_object *obj = kgsl_object_from_res_id(kctx, req->res_id);

   if (!obj) {
      drm_err("Could not lookup obj: res_id=%u", req->res_id);
      goto out_error;
   }

   obj->sealed_ib_length = 0;
   if (obj->native_bo) {
      if (!req->iova || req->iova == obj->iova)
         return 0;
      drm_err("GEM_SET_IOVA refused to move native KGSL object res_id=%u", req->res_id);
      goto out_error;
   }

   /* Never explicitly unbind: a submit referencing this BO may still be on
    * the GPU (drm/msm pins submit BOs until retire; guest turnip relies on
    * that — eager unbinds made the CP read zeros mid-flight, deterministic
    * "opcode error | opcode=0x00000000" hard faults).  KGSL's VBO machinery
    * makes stale ranges safe: a bind holds a reference on the child (pages
    * outlive GPUOBJ_FREE) and a later bind over the same range removes or
    * splits the stale entries and drops their references (kgsl_vbo.c,
    * kgsl_memdesc_add_range).  The range simply stays mapped until the guest
    * reuses the VA — exactly the msm lifetime the guest assumes.
    */
   if (!req->iova) {
      drm_dbg("GEM_SET_IOVA ctx-slice=%d res_id=%u old=0x%" PRIx64
              " new=0x0", kctx->va_slice_idx, req->res_id, obj->iova);
      obj->iova = 0;
      return 0;
   }

   drm_dbg("GEM_SET_IOVA ctx-slice=%d res_id=%u old=0x%" PRIx64
           " new=0x%" PRIx64 " size=0x%" PRIx64,
           kctx->va_slice_idx, req->res_id, obj->iova, req->iova,
           obj->blob_size);
   if (!kgsl_iova_in_slice(kctx, req->iova, obj->blob_size)) {
      drm_err("GEM_SET_IOVA res_id=%u crosses ctx slice=%d: iova=0x%" PRIx64
              " size=0x%" PRIx64, req->res_id, kctx->va_slice_idx,
              req->iova, obj->blob_size);
      if (!kgsl_relax_slice_checks())
         goto out_error;
   }

   /* Paged arena BOs: re-stitch the same runs at the new iova (old ranges
    * stay until overwritten, per the no-unbind rule). */
   if (!obj->mem_id) {
      if (obj->nr_runs && kgsl_vbo_bind_runs(kctx, obj, req->iova))
         goto out_error;
      obj->iova = req->iova;
      return 0;
   }

   if (obj->iova != req->iova) {
      int ret = kgsl_vbo_bind(kctx, obj, req->iova);
      if (ret)
         goto out_error;
   }

   return 0;

out_error:
   if (kctx->shmem)
      kctx->shmem->async_error++;
   return 0;
}

static int
kgsl_map_object(struct kgsl_context *kctx, struct kgsl_object *obj)
{
   if (obj->map)
      return 0;

   if (obj->arena_backed) {
      obj->map = g_blob_arena.host_va + obj->arena_offset;
      return 0;
   }

   /* Paged arena BOs have no backing fd of their own: stitch their runs of
    * the arena memfd into one linear view (mirror of what the guest does with
    * its stage-1 tables). */
   if (!obj->mem_id) {
      if (!kctx->arena || !obj->nr_runs)
         return -ENOENT;
      uint8_t *span = mmap(NULL, obj->blob_size, PROT_NONE,
                           MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
      if (span == MAP_FAILED)
         return -ENOMEM;
      uint64_t off = 0;
      for (uint32_t i = 0; i < obj->nr_runs && off < obj->blob_size; i++) {
         uint64_t len = MIN2(obj->runs[i].len, obj->blob_size - off);
         if (mmap(span + off, len, PROT_READ | PROT_WRITE,
                  MAP_SHARED | MAP_FIXED, kctx->arena->dmabuf_fd,
                  obj->runs[i].arena_off) == MAP_FAILED) {
            drm_err("stitch mmap failed: %s", strerror(errno));
            munmap(span, obj->blob_size);
            return -ENOMEM;
         }
         off += len;
      }
      obj->map = span;
      return 0;
   }

   /* Our own BOs already keep a host mapping of the memfd for the KGSL useraddr
    * import -- reuse it rather than mapping twice.
    */
   if (obj->host_map) {
      obj->map = obj->host_map;
      return 0;
   }

   uint8_t *map = mmap(NULL, obj->blob_size, PROT_READ | PROT_WRITE,
                       MAP_SHARED, obj->dmabuf_fd, 0);
   if (map == MAP_FAILED) {
      drm_err("mmap failed: %s", strerror(errno));
      return -ENOMEM;
   }

   obj->map = map;
   return 0;
}

static int
kgsl_ccmd_gem_cpu_prep(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_gem_cpu_prep_req *req = to_msm_ccmd_gem_cpu_prep_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct msm_ccmd_gem_cpu_prep_rsp *rsp = kgsl_ctx_rsp(kctx, hdr, sizeof(*rsp));

   if (!rsp)
      return -ENOMEM;

   /* The dmabuf is shared coherently with the guest through the same pages, so
    * once the referencing submit has retired there is nothing extra to do.
    * The guest polls CPU_PREP, so returning ready (0) is correct for coherent
    * memory; non-coherent cache maintenance is handled by the guest's own
    * mapping attributes.
    */
   rsp->ret = 0;
   return 0;
}

static int
kgsl_ccmd_gem_set_name(UNUSED struct drm_context *dctx, UNUSED struct vdrm_ccmd_req *hdr)
{
   /* KGSL has no per-BO debug name; accept and ignore. */
   return 0;
}

static int
kgsl_ccmd_gem_upload(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_gem_upload_req *req = to_msm_ccmd_gem_upload_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);

   if (req->pad || req->len > (hdr->len - sizeof(*req))) {
      drm_err("Invalid upload ccmd");
      return -EINVAL;
   }

   struct kgsl_object *obj = kgsl_object_from_res_id(kctx, req->res_id);
   if (!obj) {
      drm_err("No obj: res_id=%u", req->res_id);
      return -ENOENT;
   }

   if (size_add(req->off, req->len) > obj->base.size)
      return -EFAULT;

   int ret = kgsl_map_object(kctx, obj);
   if (ret)
      return ret;

   obj->sealed_ib_length = 0;
   memcpy(&obj->map[req->off], req->payload, req->len);
   ++obj->upload_generation;
   return 0;
}

static void
kgsl_scan_fault_addresses(struct drm_context *dctx, uint64_t ib_iova,
                          const uint32_t *ib, uint32_t nd)
{
   uint32_t fault_low32;
   if (!kgsl_nctx_fault_low32(&fault_low32))
      return;

   for (uint32_t w = 0; w + 1 < nd; w++) {
      if (ib[w] != fault_low32)
         continue;

      uint64_t candidate =
         (uint64_t)ib[w] | ((uint64_t)ib[w + 1] << 32);
      struct kgsl_object *cover = NULL;
      struct kgsl_object *low_owner = NULL;
      uint64_t expected = 0;
      hash_table_foreach(dctx->resource_table, ent) {
         struct kgsl_object *o = (struct kgsl_object *)ent->data;
         if (!o->iova)
            continue;
         if (candidate >= o->iova && candidate - o->iova < o->blob_size)
            cover = o;
         uint32_t low_offset = fault_low32 - (uint32_t)o->iova;
         if ((uint64_t)low_offset < o->blob_size) {
            low_owner = o;
            expected = o->iova + low_offset;
         }
      }

      if (!cover) {
         drm_log("IB-SCAN FAULT-LOW ib=0x%" PRIx64
                 "+0x%x raw=%08x:%08x candidate=0x%" PRIx64
                 " UNBOUND low-owner=%p base=0x%" PRIx64
                 " expected=0x%" PRIx64 " size=0x%" PRIx64,
                 ib_iova, w * 4, ib[w + 1], ib[w], candidate,
                 (void *)low_owner, low_owner ? low_owner->iova : 0,
                 expected, low_owner ? low_owner->blob_size : 0);
      }
   }
}

static void
kgsl_scan_reg_to_mem_addresses(struct drm_context *dctx, uint64_t ib_iova,
                               const uint32_t *ib, uint32_t nd)
{
   for (uint32_t w = 0; w < nd; w++) {
      if ((ib[w] >> 28) != 0x7 || ((ib[w] >> 16) & 0x7f) != 0x3e)
         continue;

      uint32_t payload_dwords = ib[w] & 0x3fff;
      if (payload_dwords < 3)
         continue;

      if (w + 3 >= nd) {
         drm_log("IB-SCAN TRUNCATED REG_TO_MEM ib=0x%" PRIx64
                 "+0x%x packet-dwords=%u remaining=%u",
                 ib_iova, w * 4, payload_dwords + 1, nd - w);
         continue;
      }

      uint64_t candidate =
         (uint64_t)ib[w + 2] | ((uint64_t)ib[w + 3] << 32);
      struct kgsl_object *cover = NULL;
      struct kgsl_object *low_owner = NULL;
      uint64_t expected = 0;
      hash_table_foreach(dctx->resource_table, ent) {
         struct kgsl_object *o = (struct kgsl_object *)ent->data;
         if (!o->iova)
            continue;
         if (candidate >= o->iova && candidate - o->iova < o->blob_size)
            cover = o;
         uint32_t low_offset = ib[w + 2] - (uint32_t)o->iova;
         if ((uint64_t)low_offset < o->blob_size) {
            low_owner = o;
            expected = o->iova + low_offset;
         }
      }

      if (!cover && low_owner) {
         drm_log("IB-SCAN BAD REG_TO_MEM ib=0x%" PRIx64
                 "+0x%x raw=%08x:%08x candidate=0x%" PRIx64
                 " low-owner=%p base=0x%" PRIx64
                 " expected=0x%" PRIx64 " size=0x%" PRIx64,
                 ib_iova, (w + 2) * 4, ib[w + 3], ib[w + 2], candidate,
                 (void *)low_owner, low_owner->iova, expected,
                 low_owner->blob_size);
      }
   }
}


enum {
   KGSL_IB_INDEX_MIN_LOOKUPS = 256,
   KGSL_IB_INDEX_MIN_OBJECTS = 64,
   KGSL_IB_INDEX_MAX_OBJECTS = 16384,
};

struct kgsl_ib_object_index {
   struct kgsl_object **objects;
   size_t count;
};

static bool
kgsl_object_covers(const struct kgsl_object *obj, uint64_t address, size_t length)
{
   if (!obj->iova || address < obj->iova)
      return false;
   const uint64_t offset = address - obj->iova;
   return offset <= obj->blob_size && length <= obj->blob_size - offset;
}

static struct kgsl_object *
kgsl_find_command_object(struct drm_context *dctx, uint64_t address, size_t length)
{
   hash_table_foreach(dctx->resource_table, entry) {
      struct kgsl_object *obj = entry->data;
      if (kgsl_object_covers(obj, address, length))
         return obj;
   }
   return NULL;
}

static int
kgsl_compare_object_iova(const void *lhs, const void *rhs)
{
   const struct kgsl_object *a = *(struct kgsl_object * const *)lhs;
   const struct kgsl_object *b = *(struct kgsl_object * const *)rhs;
   return (a->iova > b->iova) - (a->iova < b->iova);
}

static void
kgsl_ib_index_build(struct kgsl_ib_object_index *index, struct drm_context *dctx)
{
   struct hash_table *resources = dctx->resource_table;
   const size_t capacity = _mesa_hash_table_num_entries(resources);
   if (capacity < KGSL_IB_INDEX_MIN_OBJECTS || capacity > KGSL_IB_INDEX_MAX_OBJECTS)
      return;

   struct kgsl_object **objects = calloc(capacity, sizeof(*objects));
   if (!objects)
      return;

   size_t count = 0;
   hash_table_foreach(resources, entry) {
      struct kgsl_object *obj = entry->data;
      if (obj->iova && obj->blob_size)
         objects[count++] = obj;
   }
   if (count < KGSL_IB_INDEX_MIN_OBJECTS)
      goto fallback;

   qsort(objects, count, sizeof(*objects), kgsl_compare_object_iova);
   for (size_t i = 1; i < count; i++) {
      const struct kgsl_object *previous = objects[i - 1];
      if (objects[i]->iova - previous->iova < previous->blob_size)
         goto fallback;
   }
   index->objects = objects;
   index->count = count;
   return;

fallback:
   /* Overlap can change which mapping wins in the original table order. */
   free(objects);
}

static struct kgsl_object *
kgsl_ib_index_lookup(const struct kgsl_ib_object_index *index,
                     uint64_t address, size_t length)
{
   size_t low = 0;
   size_t high = index->count;
   while (low < high) {
      const size_t middle = low + (high - low) / 2;
      if (index->objects[middle]->iova <= address)
         low = middle + 1;
      else
         high = middle;
   }
   if (!low)
      return NULL;

   struct kgsl_object *obj = index->objects[low - 1];
   return kgsl_object_covers(obj, address, length) ? obj : NULL;
}

enum { KGSL_IB_MAX_DEPTH = 5, KGSL_IB_MEMO_SIZE = 512 };

struct kgsl_ib_range {
   uint64_t address;
   size_t length;
};

struct kgsl_ib_memo_entry {
   struct kgsl_ib_range range;
   unsigned depth;
};

struct kgsl_ib_link {
   size_t packet_dword;
   unsigned opcode;
   unsigned group;
};

enum kgsl_ib_issue_reason {
   KGSL_IB_ISSUE_NONE,
   KGSL_IB_ISSUE_OPAQUE_HEADER,
   KGSL_IB_ISSUE_ZERO_HEADER,
   KGSL_IB_ISSUE_TRUNCATED_PACKET,
   KGSL_IB_ISSUE_TRAILING_BYTES,
};

struct kgsl_ib_issue {
   enum kgsl_ib_issue_reason reason;
   bool reject;
   unsigned depth;
   size_t dword;
   uint32_t words[3];
   unsigned word_count;
   struct kgsl_ib_range ranges[KGSL_IB_MAX_DEPTH + 1];
   struct kgsl_ib_link links[KGSL_IB_MAX_DEPTH + 1];
};

struct kgsl_ib_publication {
   struct drm_context *dctx;
   struct kgsl_ib_coverage coverage;
   struct kgsl_submit_record *record;
   struct kgsl_ib_object_index index;
   struct kgsl_ib_range ancestry[KGSL_IB_MAX_DEPTH + 1];
   struct kgsl_ib_link links[KGSL_IB_MAX_DEPTH + 1];
   struct kgsl_ib_issue issue;
   bool record_partial;
   struct kgsl_ib_memo_entry completed[KGSL_IB_MEMO_SIZE];
};

static bool
kgsl_ib_same_range(struct kgsl_ib_range a, struct kgsl_ib_range b)
{
   return a.address == b.address && a.length == b.length;
}

static struct kgsl_ib_memo_entry *
kgsl_ib_memo_slot(struct kgsl_ib_publication *job, struct kgsl_ib_range range)
{
   uint64_t hash = (range.address >> 2) ^ range.length;
   hash ^= hash >> 33;
   hash *= UINT64_C(0xff51afd7ed558ccd);
   hash ^= hash >> 33;
   return &job->completed[hash & (KGSL_IB_MEMO_SIZE - 1)];
}

static bool
kgsl_ib_memo_contains(struct kgsl_ib_publication *job, struct kgsl_ib_range range,
                      unsigned depth)
{
   const struct kgsl_ib_memo_entry *entry = kgsl_ib_memo_slot(job, range);
   if (!kgsl_ib_same_range(entry->range, range) || entry->depth > depth)
      return false;
   job->coverage.cache_hits++;
   return true;
}

static void
kgsl_ib_memo_complete(struct kgsl_ib_publication *job, struct kgsl_ib_range range,
                      unsigned depth)
{
   struct kgsl_ib_memo_entry *entry = kgsl_ib_memo_slot(job, range);
   if (entry->range.length && !kgsl_ib_same_range(entry->range, range))
      job->coverage.cache_replacements++;
   *entry = (struct kgsl_ib_memo_entry){ .range = range, .depth = depth };
}

static struct kgsl_object *
kgsl_ib_resolve_object(struct kgsl_ib_publication *job, uint64_t address, size_t length)
{
   if (!job->index.objects && job->coverage.linear_lookups == KGSL_IB_INDEX_MIN_LOOKUPS)
      kgsl_ib_index_build(&job->index, job->dctx);
   if (job->index.objects) {
      job->coverage.indexed_lookups++;
      return kgsl_ib_index_lookup(&job->index, address, length);
   }
   job->coverage.linear_lookups++;
   return kgsl_find_command_object(job->dctx, address, length);
}

/* Match the canonical type 4/7 headers emitted by this Turnip transport.
 * The existing publication walker still accepts the wider encodings. */
static bool
kgsl_ib_canonical_header(uint32_t header, unsigned type, unsigned count)
{
   if (type == 4) {
      const unsigned reg = (header >> 8) & 0x3ffff;
      return count > 0 && count < 0x7f && reg &&
             !(header & (1u << 26)) &&
             __builtin_parity((header >> 7 & 1u) | count << 1) &&
             __builtin_parity((header >> 27 & 1u) | reg << 1);
   }

   const unsigned opcode = (header >> 16) & 0x7f;
   return !(header & 0x0f004000) &&
          __builtin_parity((header >> 15 & 1u) | count << 1) &&
          __builtin_parity((header >> 23 & 1u) | opcode << 1);
}

static void
kgsl_ib_record_issue(struct kgsl_ib_publication *job,
                     enum kgsl_ib_issue_reason reason, bool guardable,
                     unsigned depth, const uint32_t *words, size_t dwords,
                     size_t at)
{
   const bool reject = guardable && reason != KGSL_IB_ISSUE_OPAQUE_HEADER;
   struct kgsl_ib_issue *issue = &job->issue;
   if (issue->reject ||
       (!reject && (!job->record_partial || issue->reason != KGSL_IB_ISSUE_NONE)))
      return;

   *issue = (struct kgsl_ib_issue) {
      .reason = reason, .reject = reject, .depth = depth, .dword = at,
      .word_count = MIN2(dwords - at, ARRAY_SIZE(issue->words)),
   };
   for (unsigned i = 0; i < issue->word_count; i++)
      issue->words[i] = words[at + i];
   for (unsigned i = 0; i <= depth; i++) {
      issue->ranges[i] = job->ancestry[i];
      issue->links[i] = job->links[i];
   }
}

static struct kgsl_submit_object
kgsl_history_object(const struct kgsl_object *obj, bool pending_close)
{
   return (struct kgsl_submit_object) {
      .generation = obj->diagnostic_generation,
      .upload_generation = obj->upload_generation,
      .address = obj->iova, .bytes = obj->blob_size,
      .native_id = obj->mem_id, .handle = obj->base.handle,
      .resource_id = obj->base.res_id, .blob_id = obj->base.blob_id,
      .host_only = obj->host_only, .pending_close = pending_close,
   };
}

static struct kgsl_submit_span *
kgsl_history_span(struct kgsl_ib_publication *job, struct kgsl_object *obj,
                   uint64_t address, size_t length, unsigned depth,
                   struct kgsl_ib_link link)
{
   struct kgsl_submit_record *r = job->record;
   if (!r)
      return NULL;
   if (r->span_count == r->span_capacity) {
      unsigned capacity = r->span_capacity ? r->span_capacity * 2 : 32;
      void *spans = capacity > r->span_capacity ?
         realloc(r->spans, (size_t)capacity * sizeof(*r->spans)) : NULL;
      if (!spans) {
         r->spans_missing = true;
         return NULL;
      }
      r->spans = spans;
      r->span_capacity = capacity;
   }
   struct kgsl_submit_span *span = &r->spans[r->span_count++];
   *span = (struct kgsl_submit_span) {
      .object = kgsl_history_object(obj, false),
      .address = address, .bytes = length, .depth = depth,
      .parent = depth ? job->ancestry[depth - 1].address : 0,
      .packet_dword = link.packet_dword, .opcode = link.opcode, .group = link.group,
   };
   return span;
}

/* Preserve identities of the existing live/pending BOs, not their contents.
 * This makes descriptor/shader/resource addresses resolvable after handles
 * close or native IDs are reused, without pinning a second BO pool. */
static void
kgsl_history_capture_objects(struct kgsl_context *kctx, struct kgsl_submit_record *r)
{
   unsigned count = 0;
   hash_table_foreach(kctx->base.resource_table, entry)
      ++count;
   for (struct kgsl_object *o = kctx->native_pending; o; o = o->native_next)
      ++count;
   r->objects = count ? calloc(count, sizeof(*r->objects)) : NULL;
   if (count && !r->objects) {
      r->objects_missing = true;
      return;
   }
   hash_table_foreach(kctx->base.resource_table, entry)
      r->objects[r->object_count++] = kgsl_history_object(to_kgsl_object(entry->data), false);
   for (struct kgsl_object *o = kctx->native_pending; o; o = o->native_next)
      r->objects[r->object_count++] = kgsl_history_object(o, true);
   for (unsigned i = 0; i < r->span_count; i++) {
      struct kgsl_submit_span *span = &r->spans[i];
      struct kgsl_object *obj = kgsl_find_command_object(&kctx->base, span->address, span->bytes);
      if (!obj || obj->diagnostic_generation != span->object.generation ||
          kgsl_map_object(kctx, obj)) {
         r->spans_missing = true;
         continue;
      }
      void *bytes = obj->map + (span->address - obj->iova);
      span->at_submit = kgsl_history_fingerprint(bytes, span->bytes);
      kgsl_cache_clean_inv(bytes, span->bytes);
   }
}

static bool
kgsl_publish_guest_ib(struct kgsl_ib_publication *job, struct kgsl_object *obj,
                      uint64_t address, size_t length, unsigned depth,
                      struct kgsl_ib_link link, bool guardable)
{
   if (!length)
      return true;
   if (depth)
      job->coverage.nested++;
   else
      job->coverage.top++;
   if (depth > KGSL_IB_MAX_DEPTH) {
      job->coverage.depth_skips++;
      return false;
   }

   const struct kgsl_ib_range range = { .address = address, .length = length };
   for (unsigned i = 0; i < depth; i++) {
      if (kgsl_ib_same_range(job->ancestry[i], range)) {
         job->coverage.cycle_skips++;
         return false;
      }
   }
   if (kgsl_ib_memo_contains(job, range, depth))
      return true;

   job->ancestry[depth] = range;
   job->links[depth] = link;

   struct kgsl_context *kctx = to_kgsl_context(job->dctx);
   if (!obj)
      obj = kgsl_ib_resolve_object(job, address, length);
   if (!obj || kgsl_map_object(kctx, obj)) {
      if (depth)
         job->coverage.missing_nested++;
      else
         job->coverage.missing_top++;
      return false;
   }

   struct kgsl_submit_span *diag = kgsl_history_span(job, obj, address, length, depth, link);
   uint32_t *words = (uint32_t *)(obj->map + (address - obj->iova));
   const uint64_t before = diag ? kgsl_history_fingerprint(words, length) : 0;
   const bool have_diag = diag != NULL;
   const unsigned diag_index = diag ? (unsigned)(diag - job->record->spans) : 0;
   guardable = guardable && obj->native_bo && !(address & 3);

   /* Only the host can write an opaque, GPU-read-only BO. Cache one exact
    * canonical leaf span per object after completing publication. Shared
    * buffers and streams with dependencies still take the full walk. */
   const bool host_owned = obj->native_bo && obj->host_only && !obj->exportable &&
                           (obj->flags & MSM_BO_GPU_READONLY) &&
                           kgsl_object_covers(obj, address, length);
   bool sealed_leaf = depth && guardable && host_owned;
   if (sealed_leaf && obj->sealed_ib_length == length &&
       obj->sealed_ib_address == address) {
      job->coverage.cache_hits++;
      if (diag) {
         kgsl_cache_clean_inv(words, length);
         diag->before = before;
         diag->after = kgsl_history_fingerprint(words, length);
         kgsl_cache_clean_inv(words, length);
      }
      return true;
   }

   /* GEM_UPLOAD and this walk run on the same host service thread. An
    * opaque GPU-read-only BO has no guest mapping or device writer to
    * reconcile before reading. Keep the final clean before GPU submission,
    * and both passes for shared mappings and history comparisons. */
   if (!host_owned || have_diag)
      kgsl_cache_clean_inv(words, length);
   size_t dwords = length / sizeof(*words);
   size_t at = 0;
   bool complete = true;
   enum kgsl_ib_issue_reason reason = KGSL_IB_ISSUE_TRAILING_BYTES;
   while (at < dwords) {
      uint32_t header = words[at];
      unsigned type = header >> 28;
      unsigned count;
      if (type == 4)
         count = header & 0x7f;
      else if (type == 7)
         count = header & 0x3fff;
      else {
         reason = header ? KGSL_IB_ISSUE_OPAQUE_HEADER : KGSL_IB_ISSUE_ZERO_HEADER;
         break;
      }

      if (type != 4)
         sealed_leaf = false;

      /* Once a stream looks opaque to us, only its publication is eligible. */
      if (guardable)
         guardable = kgsl_ib_canonical_header(header, type, count);
      if (count > dwords - at - 1) {
         reason = KGSL_IB_ISSUE_TRUNCATED_PACKET;
         break;
      }
      const uint32_t *payload = words + at + 1;
      const unsigned opcode = (header >> 16) & 0x7f;
      if (type == 7 && (opcode == 0x3f || opcode == 0x57) && count >= 3) {
         const uint64_t target = payload[0] | (uint64_t)payload[1] << 32;
         complete &= kgsl_publish_guest_ib(
            job, NULL, target, (payload[2] & 0xfffff) * 4u, depth + 1,
            (struct kgsl_ib_link){ .packet_dword = at, .opcode = opcode },
            guardable && count == 3);
      } else if (type == 7 && opcode == 0x43) {
         for (unsigned i = 0; i + 2 < count; i += 3) {
            /* Count occupies bits 0..15. Disable / immediate groups have no
             * indirect command stream to publish. */
            if (payload[i] & ((1u << 17) | (1u << 18) | (1u << 19)))
               continue;
            const uint64_t target = payload[i + 1] | (uint64_t)payload[i + 2] << 32;
            complete &= kgsl_publish_guest_ib(
               job, NULL, target, (payload[i] & 0xffff) * 4u, depth + 1,
               (struct kgsl_ib_link){ .packet_dword = at, .opcode = opcode,
                                      .group = i / 3 },
               guardable && count % 3 == 0);
         }
      }
      at += count + 1;
   }
   const bool parsed = at == dwords && length % sizeof(*words) == 0;
   if (!parsed) {
      kgsl_ib_record_issue(job, reason, guardable, depth, words, dwords, at);
      if (depth)
         job->coverage.partial_nested++;
      else
         job->coverage.partial_top++;
   }
   kgsl_cache_clean_inv(words, length);
   if (have_diag) {
      /* Recursion can realloc spans: reacquire by index, never keep its old pointer. */
      diag = &job->record->spans[diag_index];
      diag->before = before;
      diag->after = kgsl_history_fingerprint(words, length);
      kgsl_cache_clean_inv(words, length);
   }
   if (!complete || !parsed)
      return false;

   if (sealed_leaf && guardable) {
      obj->sealed_ib_address = address;
      obj->sealed_ib_length = length;
   }

   /* An occupied slot can only cause a repeat walk when it is replaced. */
   kgsl_ib_memo_complete(job, range, depth);
   return true;
}

static void
kgsl_ib_report_issue(struct kgsl_context *kctx, const struct msm_ccmd_gem_submit_req *req,
                     const struct kgsl_submitqueue_state *queue,
                     const struct kgsl_ib_issue *issue)
{
   if (issue->reason == KGSL_IB_ISSUE_NONE)
      return;

   bool *reported = issue->reject ? &kctx->ib_reject_reported : &kctx->ib_partial_reported;
   if (*reported)
      return;
   *reported = true;

   static const char *const reasons[] = {
      [KGSL_IB_ISSUE_OPAQUE_HEADER] = "opaque_header",
      [KGSL_IB_ISSUE_ZERO_HEADER] = "zero_header",
      [KGSL_IB_ISSUE_TRUNCATED_PACKET] = "truncated_packet",
      [KGSL_IB_ISSUE_TRAILING_BYTES] = "trailing_bytes",
   };
   drm_err("YUDI_KGSL_IB_PUBLICATION slice=%d ctx=%u queue_gen=%" PRIu64
           " ts=%u action=%s reason=%s depth=%u dword=%zu words=%u:%08x,%08x,%08x",
           kctx->va_slice_idx, req->queue_id, queue->generation, req->fence,
           issue->reject ? "reject" : "observe", reasons[issue->reason],
           issue->depth, issue->dword, issue->word_count,
           issue->words[0], issue->words[1], issue->words[2]);
   for (unsigned i = 0; i <= issue->depth; i++) {
      drm_err("YUDI_KGSL_IB_ANCESTRY ctx=%u queue_gen=%" PRIu64 " ts=%u level=%u"
              " iova=0x%" PRIx64 " bytes=%zu parent_opcode=0x%x parent_dword=%zu group=%u",
              req->queue_id, queue->generation, req->fence, i,
              issue->ranges[i].address, issue->ranges[i].length,
              issue->links[i].opcode, issue->links[i].packet_dword,
              issue->links[i].group);
   }
}

/*
 * GEM_SUBMIT: translate the msm submit (bo table + cmd table) into a KGSL
 * GPU_COMMAND.  Each IB cmd references the VBO (which holds every BO mapping)
 * at the guest iova; the guest-assigned seqno is passed through as the KGSL
 * user-generated timestamp.
 */
static int
kgsl_ccmd_gem_submit(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_gem_submit_req *req = to_msm_ccmd_gem_submit_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);

   if (kctx->use_context_faults &&
       __atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE))
      return -EPROTO;

   size_t sz = sizeof(*req);
   sz = size_add(sz, size_mul(req->nr_bos, sizeof(struct drm_msm_gem_submit_bo)));
   sz = size_add(sz, size_mul(req->nr_cmds, sizeof(struct drm_msm_gem_submit_cmd)));
   if (sz > hdr->len) {
      drm_err("out of bounds: nr_bos=%u, nr_cmds=%u", req->nr_bos, req->nr_cmds);
      return -ENOSPC;
   }

   const struct drm_msm_gem_submit_bo *bos = (void *)req->payload;
   const struct drm_msm_gem_submit_cmd *cmds =
      (void *)&req->payload[req->nr_bos * sizeof(struct drm_msm_gem_submit_bo)];

   if (req->nr_cmds == 0)
      return 0;

   struct kgsl_command_object *kcmds =
      calloc(req->nr_cmds, sizeof(*kcmds));
   if (!kcmds)
      return -ENOMEM;

   struct kgsl_submit_record record = {0};
   bool record_history = false;
   if (kctx->trace_submit_history) {
      pthread_mutex_lock(&kctx->submit_history_lock);
      record_history = !kctx->submit_history_dumped;
      pthread_mutex_unlock(&kctx->submit_history_lock);
   }
   if (record_history) {
      /* Reclaim only actual retired, fault-checked queue generations. */
      hash_table_foreach(kctx->submitqueues, entry) {
         struct kgsl_submitqueue_state *q = entry->data;
         kgsl_read_retired(kctx, (uintptr_t)entry->key, q);
      }
   }
   unsigned n = 0;
   uint64_t publish_ns = 0;
   struct kgsl_ib_publication publication = {
      .dctx = dctx,
      .record = record_history ? &record : NULL,
      .record_partial = kctx->trace_submit_history && !kctx->ib_partial_reported,
   };
   for (uint32_t i = 0; i < req->nr_cmds; i++) {
      const struct drm_msm_gem_submit_cmd *c = &cmds[i];

      if (c->type != MSM_SUBMIT_CMD_BUF &&
          c->type != MSM_SUBMIT_CMD_IB_TARGET_BUF)
         continue;

      if (c->submit_idx >= req->nr_bos) {
         drm_err("submit_idx %u out of range", c->submit_idx);
         goto invalid_command;
      }

      struct kgsl_object *obj =
         kgsl_object_from_res_id(kctx, bos[c->submit_idx].handle);
      if (!obj || !obj->iova) {
         drm_err("cmd bo res_id=%u has no iova", bos[c->submit_idx].handle);
         goto invalid_command;
      }

      /* KGSL receives a raw GPU command object. Reject wrapped or truncated
       * ranges before constructing it; otherwise a malformed guest command can
       * make the CP fetch beyond the host mapping and turn into a page fault. */
      if ((uint64_t)c->submit_offset > obj->blob_size ||
          (uint64_t)c->size > obj->blob_size - c->submit_offset) {
         drm_err("submit range out of bounds: ctx-slice=%d res_id=%u "
                 "offset=0x%x size=0x%x blob=0x%" PRIx64,
                 kctx->va_slice_idx, bos[c->submit_idx].handle,
                 c->submit_offset, c->size, obj->blob_size);
         goto invalid_command;
      }

      drm_dbg("GEM_SUBMIT ctx-slice=%d queue=%u fence=%u res_id=%u "
              "iova=0x%" PRIx64 " offset=0x%x size=0x%x",
              kctx->va_slice_idx, req->queue_id, req->fence,
              bos[c->submit_idx].handle, obj->iova, c->submit_offset,
              c->size);

      kcmds[n++] = (struct kgsl_command_object) {
         .gpuaddr = obj->iova + c->submit_offset,
         .size = c->size,
         .flags = KGSL_CMDLIST_IB,
         .id = obj->native_bo ? obj->mem_id : kctx->vbo_id,
      };

      if (kctx->publish_guest_ibs) {
         const uint64_t before = kctx->trace_submit_history ? kgsl_monotonic_ns() : 0;
         const bool validate = kctx->guard_guest_ibs &&
                               c->type == MSM_SUBMIT_CMD_BUF && !c->nr_relocs;
         kgsl_publish_guest_ib(
            &publication, obj, obj->iova + c->submit_offset, c->size, 0,
            (struct kgsl_ib_link){ .group = i }, validate);
         if (before) {
            const uint64_t after = kgsl_monotonic_ns();
            if (after >= before)
               publish_ns += after - before;
         }
      }

      /* NCTX_IB_CHECK: host-side visibility probe for the CP-reads-zeros
       * fault — dump the IB's first/last dwords as the CPU sees them at
       * submit time.  Valid cmdstreams start with type4/type7 headers
       * (0x4xxxxxxx/0x7xxxxxxx); zeros here mean the guest's writes never
       * reached these pages, zeros only at the GPU mean a bad VBO binding. */
      if (getenv("NCTX_IB_CHECK") && !kgsl_map_object(kctx, obj)) {
         const uint32_t *ib = (uint32_t *)(obj->map + c->submit_offset);
         uint32_t nd = c->size / 4;
         drm_log("IB-CHECK iova=0x%" PRIx64 " size=0x%x head=%08x %08x %08x %08x tail=%08x %08x %08x %08x",
                 obj->iova + c->submit_offset, c->size,
                 nd > 0 ? ib[0] : 0, nd > 1 ? ib[1] : 0,
                 nd > 2 ? ib[2] : 0, nd > 3 ? ib[3] : 0,
                 nd > 3 ? ib[nd - 4] : 0, nd > 2 ? ib[nd - 3] : 0,
                 nd > 1 ? ib[nd - 2] : 0, nd > 0 ? ib[nd - 1] : 0);

         /* System Settings reproducibly faults after consuming 0x100 dwords
          * from its 0x7ffc-byte IB, and after 0x13a0 dwords from its
          * 0x85e4-byte IB.  Capture the host-visible command words around both
          * CP positions without turning every submit into a full IB dump. */
         uint32_t window_dw = 0;
         if (c->size == 0x7ffc)
            window_dw = 0xf0;
         else if (c->size == 0x85e4)
            window_dw = 0x1390;

         if (window_dw && window_dw + 8 <= nd) {
            for (uint32_t w = window_dw; w < window_dw + 0x28; w += 8) {
               drm_log("IB-WINDOW iova=0x%" PRIx64 "+0x%x "
                       "%08x %08x %08x %08x %08x %08x %08x %08x",
                       obj->iova + c->submit_offset, w * 4,
                       ib[w], ib[w + 1], ib[w + 2], ib[w + 3],
                       ib[w + 4], ib[w + 5], ib[w + 6], ib[w + 7]);
            }
         }
         /* Do not leave host cache aliases behind after the diagnostic read.
          * The guest updates these shared BOs through a WC mapping; a later
          * GPU access must not snoop a stale line populated by this probe. */
         kgsl_cache_clean_inv((void *)ib, c->size);
      }

      /* NCTX_IB_SCAN: walk the IB1 for CP_INDIRECT_BUFFER (type7, opcode
       * 0x3f) calls and verify each IB2 target against our object table:
       * is the target iova inside a bound BO, and is its content non-zero
       * host-side?  Directly answers "unbound target" vs "unwritten pages"
       * for the recurring CP opcode-0 hard fault at ib1+0xD968. */
      if (getenv("NCTX_IB_SCAN") && !kgsl_map_object(kctx, obj)) {
         const uint32_t *ib = (uint32_t *)(obj->map + c->submit_offset);
         uint32_t nd = c->size / 4;
         for (uint32_t w = 0; w + 3 < nd; w++) {
            if ((ib[w] >> 28) != 0x7 || ((ib[w] >> 16) & 0x7f) != 0x3f)
               continue;
            uint64_t tgt = (uint64_t)ib[w + 1] | ((uint64_t)ib[w + 2] << 32);
            uint32_t tsz = ib[w + 3] & 0xfffff; /* dwords */
            /* find a BO covering tgt */
            struct kgsl_object *tobj = NULL;
            hash_table_foreach(dctx->resource_table, ent) {
               struct kgsl_object *o = (struct kgsl_object *)ent->data;
               if (o->iova && tgt >= o->iova && tgt < o->iova + o->blob_size) {
                  tobj = o;
                  break;
               }
            }
            uint32_t thead = 0;
            if (tobj && !kgsl_map_object(kctx, tobj)) {
               uint64_t target_offset = tgt - tobj->iova;
               uint64_t available_dwords =
                  (tobj->blob_size - target_offset) / sizeof(uint32_t);
               uint32_t target_dwords =
                  MIN2((uint64_t)tsz, available_dwords);
               const uint32_t *target_ib =
                  (const uint32_t *)(tobj->map + target_offset);
               if (target_dwords)
                  thead = target_ib[0];
               kgsl_scan_fault_addresses(dctx, tgt, target_ib,
                                         target_dwords);
               kgsl_scan_reg_to_mem_addresses(dctx, tgt, target_ib,
                                              target_dwords);
               kgsl_cache_clean_inv((void *)target_ib,
                                    target_dwords * sizeof(uint32_t));
            }
            drm_log("IB-SCAN ib1=0x%" PRIx64 "+0x%x -> ib2=0x%" PRIx64 " sz=0x%x %s head=%08x",
                    obj->iova + c->submit_offset, w * 4, tgt, tsz,
                    tobj ? "BOUND" : "UNBOUND!", thead);
            w += 3;
         }

         /* Also inspect every adjacent dword pair as a possible 64-bit GPU
          * address.  Only emit a line when its low dword matches the fault
          * under investigation and the reconstructed address is not covered
          * by a currently bound BO.  This catches a torn/overwritten high
          * dword without flooding the log with ordinary command payload. */
         kgsl_scan_fault_addresses(dctx, obj->iova + c->submit_offset,
                                   ib, nd);
         kgsl_scan_reg_to_mem_addresses(dctx,
                                        obj->iova + c->submit_offset, ib, nd);
         kgsl_cache_clean_inv((void *)ib, c->size);
      }
   }

   const struct hash_entry *entry = _mesa_hash_table_search(
      kctx->submitqueues, (void *)(uintptr_t)req->queue_id);
   if (!entry) {
      drm_err("unknown submitqueue: %u", req->queue_id);
      goto invalid_command;
   }
   struct kgsl_submitqueue_state *queue = entry->data;
   kgsl_ib_report_issue(kctx, req, queue, &publication.issue);
   if (publication.issue.reject)
      goto invalid_command;
   free(publication.index.objects);
   const unsigned ring_idx = queue->ring_idx;

   struct kgsl_gpu_command cmd = {
      .flags = KGSL_CMDBATCH_SUBMIT_IB_LIST,
      .cmdlist = (uintptr_t)kcmds,
      .cmdsize = sizeof(struct kgsl_command_object),
      .numcmds = n,
      .context_id = req->queue_id,
      .timestamp = req->fence, /* guest-assigned seqno (USER_GENERATED_TS) */
   };

   uint64_t history_sequence = 0;
   if (record_history) {
      record.coverage = publication.coverage;
      record.queue_generation = queue->generation;
      record.queue_id = req->queue_id;
      record.timestamp = req->fence;
      record.ring = ring_idx;
      record.ibs = n;
      record.publish_ns = publish_ns;
      kgsl_history_capture_objects(kctx, &record);
      history_sequence = kgsl_submit_history_begin(kctx, &record);
   }
   int ret = kgsl_ioctl(dctx->fd, IOCTL_KGSL_GPU_COMMAND, &cmd);
   const int error = ret ? errno : 0;
   kgsl_submit_history_end(kctx, history_sequence, error);
   free(kcmds);

   if (error) {
      drm_err("GPU_COMMAND failed: %s", strerror(error));
      /* KGSL can report a context fault even when the timestamp is queued.
       * Subsequent fence observations must carry that fault to the guest. */
      if (error == EPROTO)
         __atomic_store_n(&kctx->wait_faulted, 1, __ATOMIC_RELEASE);
      /* Failed submissions are not pending GPU work. Freeze once rather
       * than accumulating failed records outside KGSL's admission bound. */
      kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
         .event = "submit_ioctl", .queue_id = req->queue_id,
         .timestamp = req->fence, .error = error, .dump = true,
      });
      if (kctx->native_bos)
         kctx->slice_reclaim_uncertain = true;
      if (kctx->shmem)
         kctx->shmem->async_error++;
      /* Return the submit error before XnuDrm requests its fence. */
      return kctx->fki_pages ? -error : 0;
   }


   queue->last_timestamp = cmd.timestamp;
   queue->outstanding = true;
   kgsl_native_reap(kctx, false);

   /* Feed the ring timeline so the vdrm ring fence signals when the GPU passes
    * the seqno.  Adreno 830 defaults to TIMESTAMP_EVENT(FENCE)+poll because
    * its WAITTIMESTAMP_CTXTID path is substantially slower.  Other GPUs use
    * the timestamp path unless NCTX_NO_WAITTS is set.  NCTX_WAITTS forces the
    * timestamp path for an explicit A/B, and NCTX_NO_FENCE skips the out-fence
    * entirely for diagnostic use. */
   if (!getenv("NCTX_NO_FENCE")) {
      if (kctx->use_wait_timestamp) {
         drm_timeline_set_last_timestamp(&kctx->timelines[ring_idx - 1],
                                         req->queue_id, req->fence);
      } else {
         struct kgsl_timestamp_event_fence fence_priv = { .fence_fd = -1 };
         struct kgsl_timestamp_event event = {
            .type = KGSL_TIMESTAMP_EVENT_FENCE,
            .timestamp = req->fence,
            .context_id = req->queue_id,
            .priv = &fence_priv, /* void __user *; kernel writes fence_fd back */
            .len = sizeof(fence_priv),
         };

         if (!kgsl_ioctl(dctx->fd, IOCTL_KGSL_TIMESTAMP_EVENT, &event) &&
             fence_priv.fence_fd >= 0) {
            drm_timeline_set_last_fence_fd(&kctx->timelines[ring_idx - 1],
                                           fence_priv.fence_fd);
         }
      }
   }

   return 0;

invalid_command:
   kgsl_submit_record_clear(&record);
   free(publication.index.objects);
   free(kcmds);
   return -EINVAL;
}

static int
kgsl_ccmd_submitqueue_query(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_submitqueue_query_req *req =
      to_msm_ccmd_submitqueue_query_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct msm_ccmd_submitqueue_query_rsp *rsp =
      kgsl_ctx_rsp(kctx, hdr, size_add(sizeof(*rsp), req->len));

   if (!rsp)
      return -ENOMEM;

   /* KGSL exposes no submitqueue introspection; report empty. */
   rsp->ret = 0;
   rsp->out_len = 0;
   return 0;
}

static int
kgsl_ccmd_wait_fence(struct drm_context *dctx, struct vdrm_ccmd_req *hdr)
{
   const struct msm_ccmd_wait_fence_req *req = to_msm_ccmd_wait_fence_req(hdr);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct msm_ccmd_wait_fence_rsp *rsp = kgsl_ctx_rsp(kctx, hdr, sizeof(*rsp));

   if (!rsp)
      return -ENOMEM;

   /* Non-blocking poll (timeout 0): the guest polls if not yet signaled, so we
    * never stall the single-threaded host.  KGSL returns 0 when the GPU has
    * passed the timestamp, or -ETIMEDOUT / -EDEADLK otherwise; both are
    * reported verbatim.
    */
   struct kgsl_device_waittimestamp_ctxtid wait = {
      .context_id = req->queue_id,
      .timestamp = req->fence,
      .timeout = 0,
   };

   int error = kgsl_ioctl(dctx->fd, IOCTL_KGSL_DEVICE_WAITTIMESTAMP_CTXTID, &wait)
      ? errno : 0;
   const bool faulted = kctx->use_context_faults && (error == EPROTO || error == EDEADLK);
   if (faulted)
      __atomic_store_n(&kctx->wait_faulted, 1, __ATOMIC_RELEASE);
   if (error && error != ETIMEDOUT)
      kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
         .event = "wait_poll", .queue_id = req->queue_id, .timestamp = req->fence,
         .error = error, .is_wait = true, .dump = faulted,
      });
   rsp->ret = -kgsl_fence_status(kctx, req->queue_id, req->fence, error);
   return 0;
}

static int
kgsl_ccmd_set_debuginfo(UNUSED struct drm_context *dctx, UNUSED struct vdrm_ccmd_req *hdr)
{
   /* Guest process comm/cmdline -- no KGSL equivalent, accept and ignore. */
   return 0;
}

static const struct drm_ccmd ccmd_dispatch[] = {
#define HANDLER(N, n)                                                            \
   [MSM_CCMD_##N] = { #N, kgsl_ccmd_##n, sizeof(struct msm_ccmd_##n##_req) }
   HANDLER(NOP, nop),
   HANDLER(IOCTL_SIMPLE, ioctl_simple),
   HANDLER(GEM_NEW, gem_new),
   HANDLER(GEM_SET_IOVA, gem_set_iova),
   HANDLER(GEM_CPU_PREP, gem_cpu_prep),
   HANDLER(GEM_SET_NAME, gem_set_name),
   HANDLER(GEM_SUBMIT, gem_submit),
   HANDLER(GEM_UPLOAD, gem_upload),
   HANDLER(SUBMITQUEUE_QUERY, submitqueue_query),
   HANDLER(WAIT_FENCE, wait_fence),
   HANDLER(SET_DEBUGINFO, set_debuginfo),
#undef HANDLER
};

/*
 * ---------------------------------------------------------------------------
 * virgl_context vtable
 * ---------------------------------------------------------------------------
 */

static void
kgsl_renderer_attach_resource(struct virgl_context *vctx, struct virgl_resource *res)
{
   struct drm_context *dctx = to_drm_context(vctx);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct kgsl_object *obj = kgsl_object_from_res_id(kctx, res->res_id);

   if (obj)
      return;

   if (kgsl_diag_enabled())
      p_atomic_inc(&g_kgsl_diag.stats.attach_calls);

   drm_dbg("attach res_id=%u map_ptr=%p map_size=0x%" PRIx64 " map_info=0x%x",
           res->res_id, res->map_ptr, res->map_size, res->map_info);

   /* Cross-context import of an arena-backed BO.  Every BO on this path lives in
    * the single pre-shared arena, so when one context shares a BO to another
    * (e.g. vkcube's presented swapchain buffer imported by the weston-zink
    * compositor) the exporter (kgsl_renderer_get_blob) hands crosvm a dup of the
    * whole arena memfd (VIRGL_RESOURCE_FD_SHM) plus map_ptr = arena base + the
    * BO's offset.  virgl_resource_export_fd() would report SHM and the DMABUF-only
    * path below would silently skip it -> res_id never registered -> the guest's
    * following GEM_SET_IOVA misses -> we bump async_error -> turnip escalates that
    * to a phantom "GPU faulted or hung" device-lost (the whole 71s-crash cascade).
    * Instead recover the sub-region from map_ptr, re-import it as our own mem_id,
    * and register res_id so GEM_SET_IOVA binds it into this context's VBO. */
   if (kgsl_blob_arena_init() && res->map_ptr &&
       (uint8_t *)res->map_ptr >= g_blob_arena.host_va &&
       (uint8_t *)res->map_ptr < g_blob_arena.host_va + g_blob_arena.size) {
      uint64_t offset = (uint8_t *)res->map_ptr - g_blob_arena.host_va;
      uint64_t size = ALIGN_POT(res->map_size, getpagesize());
      if (!size || offset + size > g_blob_arena.size) {
         drm_err("arena import res_id=%u bad range off=0x%" PRIx64
                 " size=0x%" PRIx64, res->res_id, offset, size);
         return;
      }

      uint32_t kgsl_flags = KGSL_MEMFLAGS_IOCOHERENT |
         ((res->map_info == VIRGL_RENDERER_MAP_CACHE_CACHED)
             ? (KGSL_CACHEMODE_WRITEBACK << KGSL_CACHEMODE_SHIFT)
             : (KGSL_CACHEMODE_WRITECOMBINE << KGSL_CACHEMODE_SHIFT));

      if (!kgsl_blob_arena_retain(offset, size))
         return;

      uint32_t mem_id = kgsl_import_arena_region(dctx->fd, offset, size, kgsl_flags);
      if (!mem_id) {
         kgsl_blob_arena_free(offset, size);
         return;
      }

      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.arena_imports);

      uint32_t flags = res->map_info == VIRGL_RENDERER_MAP_CACHE_CACHED
         ? MSM_BO_CACHED : 0;
      struct kgsl_object *nobj = kgsl_object_create(mem_id, -1, flags, size, size);
      if (!nobj) {
         kgsl_free_gpuobj(dctx->fd, mem_id);
         kgsl_blob_arena_free(offset, size);
         return;
      }
      nobj->is_shm = true;
      nobj->arena_backed = true;
      nobj->arena_offset = offset;

      drm_context_object_set_res_id(dctx, &nobj->base, res->res_id);
      drm_dbg("arena cross-ctx import res_id=%u off=0x%" PRIx64 " size=0x%" PRIx64
              " mem_id=%u", res->res_id, offset, size, mem_id);
      return;
   }

   int fd;
   enum virgl_resource_fd_type fd_type = virgl_resource_export_fd(res, &fd);
   if (fd_type != VIRGL_RESOURCE_FD_DMABUF) {
      if (fd_type != VIRGL_RESOURCE_FD_INVALID)
         close(fd);
      return;
   }

   /* Import an externally-created dmabuf (another context, or the display) so
    * this context can reference it.  Its iova arrives later via GEM_SET_IOVA.
    */
   uint32_t mem_id = kgsl_import_dmabuf(dctx->fd, fd, 0);
   if (!mem_id) {
      close(fd);
      return;
   }

   if (kgsl_diag_enabled())
      p_atomic_inc(&g_kgsl_diag.stats.dmabuf_imports);

   off_t size = lseek(fd, 0, SEEK_END);
   if (size < 0) {
      drm_err("lseek failed: %s", strerror(errno));
      kgsl_free_gpuobj(dctx->fd, mem_id);
      close(fd);
      return;
   }

   struct kgsl_object *nobj =
      kgsl_object_create(mem_id, fd, 0, size, ALIGN_POT(size, getpagesize()));
   if (!nobj) {
      kgsl_free_gpuobj(dctx->fd, mem_id);
      close(fd);
      return;
   }

   drm_context_object_set_res_id(dctx, &nobj->base, res->res_id);
}

static enum virgl_resource_fd_type
kgsl_renderer_export_opaque_handle(struct virgl_context *vctx,
                                   struct virgl_resource *res, int *out_fd)
{
   struct drm_context *dctx = to_drm_context(vctx);
   struct kgsl_context *kctx = to_kgsl_context(dctx);
   struct kgsl_object *obj = kgsl_object_from_res_id(kctx, res->res_id);

   if (!obj) {
      drm_err("invalid res_id %u", res->res_id);
      return VIRGL_RESOURCE_FD_INVALID;
   }

   if (!obj->exportable)
      return VIRGL_RESOURCE_FD_INVALID;

   int fd = os_dupfd_cloexec(obj->arena_backed ? g_blob_arena.fd : obj->dmabuf_fd);
   if (fd < 0) {
      drm_err("dup failed: %s", strerror(errno));
      return VIRGL_RESOURCE_FD_INVALID;
   }

   if (kgsl_diag_enabled()) {
      p_atomic_inc(&g_kgsl_diag.stats.opaque_exports);
      if (obj->arena_backed)
         p_atomic_inc(&g_kgsl_diag.stats.arena_opaque_exports);
   }

   *out_fd = fd;
   return obj->arena_backed ? VIRGL_RESOURCE_FD_SHM : VIRGL_RESOURCE_FD_DMABUF;
}

/* Arena-mode variant of drm_context_get_shmem_blob(): the generic helper backs
 * the shmem control buffer with its own memfd, whose host mapping lies outside
 * the pre-shared arena — crosvm's arena mode (sentinel offsets only) rejects
 * such blobs.  Sub-allocate from the arena instead and hand back map_ptr so
 * the resource maps inside it.  Host and guest both map this range cacheable,
 * so no explicit maintenance is needed (unlike the WC-mapped BOs). */
static int
kgsl_get_arena_shmem_blob(struct kgsl_context *kctx, uint64_t blob_size,
                          uint32_t blob_flags, struct virgl_context_blob *blob)
{
   struct drm_context *dctx = &kctx->base;

   if (blob_flags != VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE) {
      drm_err("invalid blob_flags: 0x%x", blob_flags);
      return -EINVAL;
   }
   if (dctx->shmem || dctx->blob_size) {
      drm_err("there can be only one!");
      return -EINVAL;
   }
   if (blob_size < sizeof(*kctx->shmem) || blob_size > UINT32_MAX) {
      drm_err("invalid blob size 0x%" PRIx64, blob_size);
      return -EINVAL;
   }

   int fd = os_dupfd_cloexec(g_blob_arena.fd);
   if (fd < 0) {
      drm_err("arena dup failed: %s", strerror(errno));
      return -ENOMEM;
   }

   uint64_t offset;
   if (!kgsl_blob_arena_alloc(blob_size, &offset)) {
      drm_err("arena exhausted for shmem blob (size=0x%" PRIx64 ")", blob_size);
      close(fd);
      return -ENOMEM;
   }

   /* Arena ranges are recycled — scrub whatever the last tenant left. */
   uint8_t *ptr = g_blob_arena.host_va + offset;
   memset(ptr, 0, blob_size);

   dctx->shmem = (struct vdrm_shmem *)ptr;
   dctx->shmem->rsp_mem_offset = sizeof(*kctx->shmem);
   dctx->rsp_mem = ptr + sizeof(*kctx->shmem);
   dctx->rsp_mem_sz = blob_size - sizeof(*kctx->shmem);
   dctx->blob_size = blob_size;

   kctx->shmem_arena_backed = true;
   kctx->shmem_arena_offset = offset;

   blob->type = VIRGL_RESOURCE_FD_SHM;
   blob->u.fd = fd;
   blob->map_ptr = ptr;
   blob->map_info = VIRGL_RENDERER_MAP_CACHE_CACHED;
   return 0;
}

static int
kgsl_get_fki_shmem_blob(struct kgsl_context *kctx, uint64_t blob_size,
                        uint32_t blob_flags, struct virgl_context_blob *blob)
{
   struct drm_context *dctx = &kctx->base;
   const size_t header_size = sizeof(*kctx->shmem);
   if (blob_flags != VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE ||
       dctx->shmem || dctx->blob_size ||
       blob_size < header_size || blob_size > UINT32_MAX ||
       (blob_size & (FKI_GUEST_PAGE_SIZE - 1)))
      return -EINVAL;

   int fd = open("/dev/fki-carve", O_RDWR | O_CLOEXEC);
   if (fd < 0)
      return -errno;
   struct fki_shm_alloc alloc = { .size = blob_size };
   uint64_t start = kctx->trace_alloc ? kgsl_alloc_time_ns() : 0;
   int error = ioctl(fd, FKI_SHM_ALLOC, &alloc) ? errno : 0;
   kgsl_trace_alloc("fki-carve", blob_size, start, error);
   if (error) {
      close(fd);
      return -error;
   }
   if (alloc.size_out != blob_size || (alloc.pa & (FKI_GUEST_PAGE_SIZE - 1))) {
      close(fd);
      return -EINVAL;
   }
   uint8_t *ptr = mmap(NULL, blob_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
   if (ptr == MAP_FAILED) {
      int error = -errno;
      close(fd);
      return error;
   }

   /* The carve allocator reuses ranges. Reset the response header and area. */
   memset(ptr, 0, blob_size);
   dctx->shmem = (struct vdrm_shmem *)ptr;
   dctx->shmem->rsp_mem_offset = header_size;
   dctx->rsp_mem = ptr + header_size;
   dctx->rsp_mem_sz = blob_size - header_size;
   dctx->blob_size = blob_size;
   blob->type = VIRGL_RESOURCE_FD_SHM;
   blob->u.fd = fd;
   blob->map_info = VIRGL_RENDERER_MAP_CACHE_CACHED;
   return 0;
}

static int
kgsl_renderer_get_blob(struct virgl_context *vctx, uint32_t res_id, uint64_t blob_id,
                       uint64_t blob_size, uint32_t blob_flags,
                       struct virgl_context_blob *blob)
{
   struct drm_context *dctx = to_drm_context(vctx);
   struct kgsl_context *kctx = to_kgsl_context(dctx);

   if ((blob_id >> 32) != 0) {
      drm_err("invalid blob_id: %" PRIu64, blob_id);
      return -EINVAL;
   }

   /* blob_id 0 is the msm shmem control buffer. */
   if (blob_id == 0) {
      int ret;
      if (kctx->fki_pages)
         ret = kgsl_get_fki_shmem_blob(kctx, blob_size, blob_flags, blob);
      else if (kgsl_blob_arena_init())
         ret = kgsl_get_arena_shmem_blob(kctx, blob_size, blob_flags, blob);
      else
         ret = drm_context_get_shmem_blob(dctx, "kgsl-shmem", sizeof(*kctx->shmem),
                                          blob_size, blob_flags, blob);
      if (ret)
         return ret;
      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.shmem_blob_exports);
      kctx->shmem = to_msm_shmem(dctx->shmem);
      return 0;
   }

   if (!drm_context_res_id_unused(dctx, res_id)) {
      drm_err("Invalid res_id %u", res_id);
      return -EINVAL;
   }

   struct kgsl_object *obj = kgsl_object_from_blob_id(kctx, blob_id);
   if (!obj) {
      drm_err("No object for blob_id %" PRIu64, blob_id);
      return -ENOENT;
   }

   if (obj->native_bo) {
      if (obj->blob_size != blob_size ||
          (obj->host_only ? blob_flags != 0 :
                           !(blob_flags & VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE))) {
         kgsl_native_destroy_object(kctx, obj);
         return -EINVAL;
      }
      int fd = -1;
      if (!obj->host_only) {
         fd = os_dupfd_cloexec(obj->dmabuf_fd);
         if (fd < 0) {
            const int ret = -errno;
            kgsl_native_destroy_object(kctx, obj);
            return ret;
         }
      }
      if (!_mesa_hash_table_insert(dctx->resource_table, (void *)(uintptr_t)res_id, obj)) {
         if (fd >= 0)
            close(fd);
         kgsl_native_destroy_object(kctx, obj);
         return -ENOMEM;
      }
      obj->base.res_id = res_id;
      obj->exported = true;
      obj->exportable = !obj->host_only;
      if (obj->host_only) {
         blob->type = VIRGL_RESOURCE_OPAQUE_HANDLE;
         blob->u.opaque_handle = obj->base.handle;
         return 0;
      }
      blob->type = VIRGL_RESOURCE_FD_DMABUF;
      blob->u.fd = fd;
      blob->fd_offset = 0;
      blob->map_info = (obj->flags & (MSM_BO_CACHED | MSM_BO_CACHED_COHERENT))
         ? VIRGL_RENDERER_MAP_CACHE_CACHED : VIRGL_RENDERER_MAP_CACHE_WC;
      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.dmabuf_blob_exports);
      return 0;
   }

   if (obj->exported) {
      drm_err("Already exported!");
      return -EINVAL;
   }

   if (obj->blob_size != blob_size) {
      drm_err("Invalid blob size 0x%" PRIx64 " != 0x%" PRIx64, obj->blob_size, blob_size);
      return -EINVAL;
   }

   drm_context_object_set_res_id(dctx, &obj->base, res_id);

   /* Paged arena BOs have no backing fd of their own, but the guest still
    * creates a virtio resource for each one (submits reference BOs by res_id).
    * Hand back a dup of the arena memfd so the resource plumbing is satisfied;
    * the guest never maps these (CPU access goes through its own stage-1
    * stitch of the arena) and the fd dies with the resource. */
   if (!obj->mem_id) {
      if (!kctx->arena)
         return -EINVAL;
      int afd = os_dupfd_cloexec(kctx->arena->dmabuf_fd);
      if (afd < 0)
         return -EINVAL;
      blob->type = VIRGL_RESOURCE_FD_SHM;
      blob->u.fd = afd;
      blob->map_info = VIRGL_RENDERER_MAP_CACHE_WC;
      obj->exported = true;
      obj->exportable = false;
      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.paged_blob_exports);
      return 0;
   }

   if (obj->arena_backed) {
      int fd = os_dupfd_cloexec(g_blob_arena.fd);
      if (fd < 0) {
         drm_err("arena dup failed: %s", strerror(errno));
         return -EINVAL;
      }
      blob->type = VIRGL_RESOURCE_FD_SHM;
      blob->u.fd = fd;
      blob->map_ptr = g_blob_arena.host_va + obj->arena_offset;
      blob->fd_offset = obj->arena_offset;
      blob->map_info = (obj->flags & (MSM_BO_CACHED | MSM_BO_CACHED_COHERENT))
         ? VIRGL_RENDERER_MAP_CACHE_CACHED
         : VIRGL_RENDERER_MAP_CACHE_WC;
      obj->exported = true;
      obj->exportable = !!(blob_flags & VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE);
      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.arena_blob_exports);
      return 0;
   }

   /* Hand back the backing fd for the guest to map through GuestAccept.  Our own
    * BOs are THP memfds (SHM); externally-imported BOs are dmabufs.
    */
   int fd = os_dupfd_cloexec(obj->dmabuf_fd);
   if (fd < 0) {
      drm_err("dup failed: %s", strerror(errno));
      return -EINVAL;
   }

   blob->type = obj->is_shm ? VIRGL_RESOURCE_FD_SHM : VIRGL_RESOURCE_FD_DMABUF;
   blob->u.fd = fd;
   blob->fd_offset = 0;

   if (obj->flags & (MSM_BO_CACHED | MSM_BO_CACHED_COHERENT))
      blob->map_info = VIRGL_RENDERER_MAP_CACHE_CACHED;
   else
      blob->map_info = VIRGL_RENDERER_MAP_CACHE_WC;

   obj->exported = true;
   obj->exportable = !!(blob_flags & VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE);
   if (kgsl_diag_enabled())
      p_atomic_inc(&g_kgsl_diag.stats.dmabuf_blob_exports);

   return 0;
}

/* drm_timeline wait_timestamp hook: block the per-context sync thread until the
 * GPU retires (ctx_id, timestamp), bypassing TIMESTAMP_EVENT(FENCE)+sync_file.
 * The context remains alive until its timeline threads have joined. A failed
 * wait still wakes the client, with the outcome kept separately from the wake.
 * ETIMEDOUT leaves the batch pending so the timeline can wait again. */
static int
kgsl_timeline_wait_timestamp(void *arg, uint32_t ctx_id, uint32_t timestamp)
{
   struct kgsl_context *kctx = arg;
   bool diag = kgsl_diag_enabled();
   struct timespec start = { 0 };
   struct timespec end = { 0 };
   struct kgsl_device_waittimestamp_ctxtid wait = {
      .context_id = ctx_id,
      .timestamp = timestamp,
      .timeout = 3000, /* ms */
   };

   if (diag) {
      p_atomic_inc(&g_kgsl_diag.stats.wait_calls);
      clock_gettime(CLOCK_MONOTONIC, &start);
   }

   int ret = kgsl_ioctl(kctx->base.fd, IOCTL_KGSL_DEVICE_WAITTIMESTAMP_CTXTID, &wait);
   int saved_errno = errno;

   if (diag) {
      clock_gettime(CLOCK_MONOTONIC, &end);
      uint64_t start_ns = (uint64_t)start.tv_sec * NSEC_PER_SEC + start.tv_nsec;
      uint64_t end_ns = (uint64_t)end.tv_sec * NSEC_PER_SEC + end.tv_nsec;
      if (end_ns >= start_ns)
         p_atomic_add(&g_kgsl_diag.stats.wait_ns, end_ns - start_ns);
      if (ret == -1) {
         if (saved_errno == ETIMEDOUT)
            p_atomic_inc(&g_kgsl_diag.stats.wait_timeouts);
         else
            p_atomic_inc(&g_kgsl_diag.stats.wait_errors);
      }
   }

   if (ret == 0)
      return kgsl_fence_status(kctx, ctx_id, timestamp, 0);
   if (saved_errno == ETIMEDOUT)
      return ETIMEDOUT;
   __atomic_store_n(&kctx->wait_faulted, 1, __ATOMIC_RELEASE);
   kgsl_submit_history_fault(kctx, &(struct kgsl_submit_fault) {
      .event = "wait_worker", .queue_id = ctx_id, .timestamp = timestamp,
      .error = saved_errno ? saved_errno : EIO, .is_wait = true, .dump = true,
   });
   return saved_errno ? saved_errno : EIO;
}

static int
kgsl_renderer_submit_fence(struct virgl_context *vctx, uint32_t flags,
                           uint32_t ring_idx, uint64_t fence_id)
{
   struct drm_context *dctx = to_drm_context(vctx);
   struct kgsl_context *kctx = to_kgsl_context(dctx);

   if (ring_idx > g_nr_timelines) {
      drm_err("invalid ring_idx: %u", ring_idx);
      return -EINVAL;
   }

   /* ring_idx 0 is the host-CPU timeline: already passed by the time we are
    * called.  Likewise if the queue produced no out-fence, signal immediately.
    */
   if (ring_idx == 0 || !drm_timeline_has_pending(&kctx->timelines[ring_idx - 1])) {
      if (kgsl_diag_enabled())
         p_atomic_inc(&g_kgsl_diag.stats.immediate_fences);
      vctx->fence_retire(vctx, ring_idx, fence_id);
      return 0;
   }

   int ret = drm_timeline_submit_fence(&kctx->timelines[ring_idx - 1], flags, fence_id);
   if (ret == 0 && kgsl_diag_enabled())
      p_atomic_inc(&g_kgsl_diag.stats.queued_fences);
   return ret;
}

static void
kgsl_renderer_fence_retire(struct virgl_context *vctx, uint32_t ring_idx,
                           uint64_t fence_id)
{
   vctx->fence_retire(vctx, ring_idx, fence_id);
}

static void kgsl_renderer_destroy(struct virgl_context *vctx);

__attribute__((visibility("default")))
void virgl_renderer_yudi_enable_system_page_heads(void);

__attribute__((visibility("default")))
const uint64_t *virgl_renderer_yudi_get_system_page_heads(uint32_t client_id,
                                                         uint32_t res_id, uint64_t len);

__attribute__((visibility("default")))
bool virgl_renderer_yudi_enable_alias_pages(uint32_t client_id);

bool
virgl_renderer_yudi_enable_alias_pages(uint32_t client_id)
{
   struct virgl_context *ctx = virgl_context_lookup(client_id);
   if (!ctx || ctx->destroy != kgsl_renderer_destroy)
      return false;
   struct kgsl_context *kctx = to_kgsl_context(to_drm_context(ctx));
   if (!kctx->fki_pages || !kctx->dma_heap_backing)
      return false;
   kctx->fki_alias_pages = true;
   return true;
}

/* Dispatcher only. A matching daemon knows how to use the borrowed heads. */
void
virgl_renderer_yudi_enable_system_page_heads(void)
{
   g_system_page_heads_enabled = true;
}

const uint64_t *
virgl_renderer_yudi_get_system_page_heads(uint32_t client_id, uint32_t res_id, uint64_t len)
{
   if (!g_system_page_heads_enabled || !client_id || !res_id || !len ||
       (len & (FKI_GUEST_PAGE_SIZE - 1)))
      return NULL;

   struct virgl_context *ctx = virgl_context_lookup(client_id);
   if (!ctx || ctx->destroy != kgsl_renderer_destroy)
      return NULL;
   struct kgsl_context *kctx = to_kgsl_context(to_drm_context(ctx));
   struct kgsl_object *obj = kgsl_object_from_res_id(kctx, res_id);
   if (!obj || obj->base.res_id != res_id || !obj->exported || !obj->exportable ||
       len > obj->blob_size)
      return NULL;

   return obj->system_page_heads;
}

__attribute__((visibility("default")))
int virgl_renderer_yudi_context_faulted(uint32_t ctx_id);

/* Queried on the host dispatcher thread, which owns the context table. */
int
virgl_renderer_yudi_context_faulted(uint32_t ctx_id)
{
   struct virgl_context *ctx = virgl_context_lookup(ctx_id);
   if (!ctx || ctx->destroy != kgsl_renderer_destroy)
      return 0;
   struct kgsl_context *kctx = to_kgsl_context(to_drm_context(ctx));
   return __atomic_load_n(&kctx->wait_faulted, __ATOMIC_ACQUIRE);
}

static void
kgsl_renderer_destroy(struct virgl_context *vctx)
{
   struct drm_context *dctx = to_drm_context(vctx);
   struct kgsl_context *kctx = to_kgsl_context(dctx);

   kgsl_diag_report("context-destroy");

   for (unsigned i = 0; i < g_nr_timelines; i++)
      drm_timeline_fini(&kctx->timelines[i]);

   /* Arena-backed shmem: return the range and detach it, or
    * drm_context_unmap_shmem_blob() would munmap a hole into the long-lived
    * arena mapping (SIGSEGV once the offset is reused by a later BO). */
   if (kctx->shmem_arena_backed) {
      kgsl_blob_arena_free(kctx->shmem_arena_offset, dctx->blob_size);
      dctx->shmem = NULL;
      dctx->rsp_mem = NULL;
      dctx->rsp_mem_sz = 0;
      dctx->blob_size = 0;
      kctx->shmem = NULL;
      kctx->shmem_arena_backed = false;
   }

   /* The VBO is global. A closed context has to remove its own bindings before
    * returning the slice, including children whose userspace handles are gone. */
   const bool reclaim_slice = kctx->fki_pages && !kgsl_relax_slice_checks();
   const bool submissions_retired = (reclaim_slice || kctx->native_bos) &&
      kgsl_submissions_retired(kctx, true);
   if (kctx->native_bos) {
      kctx->native_teardown_retired = submissions_retired;
      if (!submissions_retired)
         kctx->slice_reclaim_uncertain = true;
      kgsl_native_reap(kctx, submissions_retired);
   }
   if (reclaim_slice && submissions_retired) {
      const int ret = kgsl_vbo_op(kctx, 0, kctx->va_slice_base,
                                  kctx->va_slice_size, KGSL_GPUMEM_RANGE_OP_UNBIND);
      kctx->slice_unbound = ret == 0;
      if (kctx->slice_unbound)
         drm_log("YUDI_KGSL_SLICE_UNBOUND slice=%d", kctx->va_slice_idx);
   }

   drm_context_deinit(dctx); /* frees remaining objects via free_object */

   if (!reclaim_slice || kctx->slice_unbound)
      kgsl_va_slice_release(kctx);
   else
      drm_err("YUDI_KGSL_SLICE_RETAINED slice=%d: GPU retirement or unbind unconfirmed",
              kctx->va_slice_idx);
   if (kctx->dma_heap_fd >= 0)
      close(kctx->dma_heap_fd);

   hash_table_foreach(kctx->submitqueues, entry)
      free(entry->data);
   _mesa_hash_table_destroy(kctx->submitqueues, NULL);

   if (kctx->trace_submit_history) {
      kgsl_submit_history_fini(kctx);
      pthread_mutex_destroy(&kctx->submit_history_lock);
   }
   free(kctx);
}

/*
 * Reserve the whole guest VA range as a single VBO, walking the size ladder
 * down until the kernel accepts it.  Returns 0 and fills *out_id / *out_base /
 * *out_size on success.
 */
static int
kgsl_alloc_vbo(int fd, uint32_t *out_id, uint64_t *out_base, uint64_t *out_size)
{
   /* The VBO flag lives in bit 34, so it can only be expressed through the
    * 64-bit-flags GPUOBJ_ALLOC ioctl (GPUMEM_ALLOC_ID's flags are 32-bit).
    * For a VBO, `size` is the virtual address range to reserve; the VBO flag
    * makes it virtual-only (no physical backing).  The alloc path does not use
    * va_len.  GPUOBJ_ALLOC does not return the gpuaddr, so query it separately
    * with GPUOBJ_INFO.
    */
   const bool a725 = g_gpu_id == 725;
   const uint64_t *sizes = a725 ? a725_vbo_sizes : vbo_size_ladder;
   const unsigned count = a725 ? ARRAY_SIZE(a725_vbo_sizes) : ARRAY_SIZE(vbo_size_ladder);
   for (unsigned i = 0; i < count; i++) {
      struct kgsl_gpuobj_alloc req = {
         .size = sizes[i],
         .flags = KGSL_MEMFLAGS_VBO,
      };

      if (kgsl_ioctl(fd, IOCTL_KGSL_GPUOBJ_ALLOC, &req)) {
         drm_dbg("GPUOBJ_ALLOC(VBO, size=0x%" PRIx64 ") failed: %s",
                 sizes[i], strerror(errno));
         continue;
      }

      struct kgsl_gpuobj_info info = { .id = req.id };
      if (kgsl_ioctl(fd, IOCTL_KGSL_GPUOBJ_INFO, &info)) {
         drm_dbg("GPUOBJ_INFO(id=%u) failed: %s", req.id, strerror(errno));
         kgsl_free_gpuobj(fd, req.id);
         continue;
      }

      if (a725 && sizes[i] > (64ull << 30)) {
         struct kgsl_gpuobj_alloc room = {
            .size = A725_IMPORT_HEADROOM,
            .flags = KGSL_MEMFLAGS_VBO,
         };
         if (kgsl_ioctl(fd, IOCTL_KGSL_GPUOBJ_ALLOC, &room)) {
            if (kgsl_free_gpuobj(fd, req.id))
               return -EIO;
            continue;
         }
         if (kgsl_free_gpuobj(fd, room.id)) {
            kgsl_free_gpuobj(fd, req.id);
            return -EIO;
         }
      }
      drm_log("VBO ok: id=%u gpuaddr=0x%" PRIx64 " size=0x%" PRIx64,
              req.id, (uint64_t)info.gpuaddr, sizes[i]);
      *out_id = req.id;
      *out_base = info.gpuaddr;
      *out_size = sizes[i];
      return 0;
   }

   drm_err("VBO allocation failed at every size: %s", strerror(errno));
   return -ENOMEM;
}

struct virgl_context *
kgsl_renderer_create(int fd, UNUSED size_t debug_len, UNUSED const char *debug_name)
{
   if (kgsl_diag_enabled())
      kgsl_diag_log("KGSL_DIAG context-create pid=%d", getpid());

   drm_log("");

   struct kgsl_context *kctx =
      calloc(1, sizeof(*kctx) + g_nr_timelines * sizeof(kctx->timelines[0]));
   if (!kctx)
      return NULL;

   kctx->use_wait_timestamp = kgsl_use_wait_timestamp();
   if (kgsl_diag_enabled())
      kgsl_diag_log("KGSL_DIAG sync-mode gpu_id=%u chip_id=0x%" PRIx64
                    " mode=%s",
                    g_gpu_id,
                    g_chip_id,
                    kctx->use_wait_timestamp ? "timestamp-wait" : "legacy-sync-file");

   /* Sentinel: no VA slice claimed yet.  fail_early / destroy only return a
    * slice when this is >= 0, so a failure before the claim below (or a double
    * free) never clears a bit that belongs to another live context. */
   kctx->va_slice_idx = -1;

   const char *fki_pages = getenv("VIRGL_KGSL_FKI_PAGES");
   kctx->fki_pages = fki_pages && strcmp(fki_pages, "1") == 0;
   kctx->use_context_faults = kctx->fki_pages && g_gpu_id == 725 &&
      kctx->use_wait_timestamp && !kgsl_getprop(fd, KGSL_PROP_CONTEXT_PROPERTY, NULL, 0);
   const char *publish_guest_ibs = getenv("YUDI_KGSL_PUBLISH_GUEST_IBS");
   kctx->publish_guest_ibs = kctx->fki_pages && publish_guest_ibs && !strcmp(publish_guest_ibs, "1");
   if (kctx->publish_guest_ibs)
      drm_log("YUDI_KGSL_PUBLISH_GUEST_IBS_ENABLED");
   const char *native_bos = getenv("YUDI_KGSL_NATIVE_BO");
   kctx->native_bos = kctx->fki_pages && native_bos && strcmp(native_bos, "1") == 0;
   if (kctx->native_bos)
      drm_log("YUDI_KGSL_NATIVE_BO_ENABLED");
   const char *guard_guest_ibs = getenv("YUDI_KGSL_GUARD_GUEST_IBS");
   kctx->guard_guest_ibs = kctx->native_bos && kctx->publish_guest_ibs &&
                          guard_guest_ibs && !strcmp(guard_guest_ibs, "1");
   if (kctx->guard_guest_ibs)
      drm_log("YUDI_KGSL_GUARD_GUEST_IBS_ENABLED");
   const char *trace_alloc = getenv("VIRGL_KGSL_TRACE_ALLOC");
   kctx->trace_alloc = trace_alloc && strcmp(trace_alloc, "1") == 0;
   kctx->dma_heap_backing = kctx->fki_pages || access("/dev/udmabuf", F_OK) != 0;
   const char *group_heap = kctx->fki_pages ? getenv("VIRGL_FKI_HEAP") : NULL;
   if (group_heap && *group_heap)
      kctx->fki_group_heap = group_heap;
   kgsl_parse_u64_env("VIRGL_FKI_HEAP_MIN_BYTES", &kctx->fki_group_min_bytes);
   const char *group_fallback = getenv("VIRGL_FKI_HEAP_FALLBACK");
   kctx->fki_group_fallback = group_fallback && strcmp(group_fallback, "1") == 0;
   const char *group_fast_fallback = getenv("VIRGL_FKI_GROUP_FAST_FALLBACK");
   kctx->fki_group_fast_fallback = group_fast_fallback && !strcmp(group_fast_fallback, "1");
   const char *video_group_first = getenv("VIRGL_FKI_VIDEO_GROUP_FIRST");
   kctx->fki_video_group_first = video_group_first &&
                                 strcmp(video_group_first, "1") == 0;

   const char *heap_path = kctx->fki_group_heap ? kctx->fki_group_heap :
      kctx->fki_pages ? fki_dma_heap_path : dma_heap_path;
   kctx->dma_heap_fd = open(heap_path, O_RDONLY | O_CLOEXEC);
   if (kctx->dma_heap_fd < 0) {
      drm_err("open %s failed: %s", heap_path, strerror(errno));
      goto fail_early;
   }

   /* All contexts share the single global VBO allocated at probe time.  KGSL
    * memory ids are per-process, so g_vbo_id is valid on this context's fd too.
    * Sharing one VBO keeps va_start stable regardless of what else (e.g. the
    * virgl 2D path) allocates GPU VA between probe and context creation -- a
    * per-context VBO would drift and no longer match the reported va_start.
    */
   kctx->vbo_id = g_vbo_id;
   kctx->vbo_base = g_va_start;

   /* Claim a disjoint VA slice for this context (geometry set at init). */
   {
      int idx = kgsl_va_slice_claim();
      if (idx < 0) {
         drm_err("out of VA slices (%u contexts)", g_va_nslices);
         goto fail_early;
      }
      kctx->va_slice_idx = idx;
      kctx->va_slice_base = g_va_start + (uint64_t)idx * g_va_slice_size;
      kctx->va_slice_size = g_va_slice_size;
      drm_log("VA slice %d: [0x%" PRIx64 ", +%lluGB)", idx,
              kctx->va_slice_base, (unsigned long long)(g_va_slice_size >> 30));
   }

   kctx->submitqueues = _mesa_hash_table_create_u32_keys(NULL);
   if (!kctx->submitqueues)
      goto fail_early;
   if (!drm_context_init(&kctx->base, fd, ccmd_dispatch, ARRAY_SIZE(ccmd_dispatch))) {
      _mesa_hash_table_destroy(kctx->submitqueues, NULL);
      goto fail_early;
   }

   const char *trace_submit_history = getenv("YUDI_KGSL_SUBMIT_HISTORY");
   if (trace_submit_history && !strcmp(trace_submit_history, "1")) {
      kctx->trace_submit_history = pthread_mutex_init(&kctx->submit_history_lock, NULL) == 0;
      if (!kctx->trace_submit_history)
         drm_err("YUDI_KGSL_SUBMIT_HISTORY unavailable");
   }

   for (unsigned i = 0; i < g_nr_timelines; i++) {
      drm_timeline_init(&kctx->timelines[i], &kctx->base.base, "kgsl-sync",
                        i + 1, kgsl_renderer_fence_retire);
      /* Timestamp mode avoids sync_file allocation; legacy mode uses the
       * TIMESTAMP_EVENT(FENCE)+poll path. */
      if (kctx->use_wait_timestamp)
         drm_timeline_set_wait_timestamp_fn(&kctx->timelines[i],
                                            kgsl_timeline_wait_timestamp,
                                            kctx);
   }

   kctx->base.base.destroy = kgsl_renderer_destroy;
   kctx->base.base.attach_resource = kgsl_renderer_attach_resource;
   kctx->base.base.export_opaque_handle = kgsl_renderer_export_opaque_handle;
   kctx->base.base.get_blob = kgsl_renderer_get_blob;
   kctx->base.base.submit_fence = kgsl_renderer_submit_fence;
   kctx->base.free_object = kgsl_renderer_free_object;

   /* msm wire protocol only requires 4-byte alignment. */
   kctx->base.ccmd_alignment = 4;

   return &kctx->base.base;

fail_early:
   /* Return the VA slice if we already claimed one.  Without this, every
    * failed create (e.g. drm_context_init OOM) permanently leaks a slice;
    * after 32 leaks all CtxCreate return ENOMEM until crosvm restarts. */
   kgsl_va_slice_release(kctx);
   if (kctx->dma_heap_fd >= 0)
      close(kctx->dma_heap_fd);
   close(fd);
   free(kctx);
   return NULL;
}

/*
 * ---------------------------------------------------------------------------
 * Probe
 * ---------------------------------------------------------------------------
 */

int
kgsl_renderer_probe(int fd, struct virgl_renderer_capset_drm *capset)
{
   if (kgsl_diag_enabled())
      kgsl_diag_log("KGSL_DIAG probe pid=%d", getpid());

   drm_log("");

   struct kgsl_devinfo devinfo = { 0 };
   if (kgsl_getprop(fd, KGSL_PROP_DEVICE_INFO, &devinfo, sizeof(devinfo))) {
      drm_err("KGSL_PROP_DEVICE_INFO failed: %s", strerror(errno));
      return -ENOTSUP;
   }

   /* freedreno's device table keys chip_id with the low (fuse/patch) byte 0 --
    * e.g. Adreno 830 is FD830 = 0x44050000 -- but KGSL reports the actual fuse
    * revision (e.g. 0x44050001).  fd_dev_info() needs an exact match (or a 0xff
    * patch wildcard the table doesn't carry), so strip the fuse byte to hit the
    * canonical entry; otherwise the guest enumerates zero devices.
    */
   const bool is_adreno_725 = devinfo.chip_id == UINT32_C(0x07030002);
   g_chip_id = is_adreno_725 ? devinfo.chip_id : devinfo.chip_id & ~UINT64_C(0xff);
   /* Some vendor KGSL builds leave devinfo.gpu_id at zero.  Keep the
    * chip-id-derived value exposed through the guest capset for compatibility;
    * the A830 fence policy below matches the canonical chip id directly. */
   g_gpu_id = is_adreno_725 ? 725 : devinfo.gpu_id;
   if (!g_gpu_id)
      g_gpu_id = ((devinfo.chip_id >> 24) & 0xff) * 100 +
                 ((devinfo.chip_id >> 16) & 0xff) * 10 +
                 ((devinfo.chip_id >>  8) & 0xff);
   drm_log("KGSL chip_id=0x%" PRIx64 " -> reported 0x%" PRIx64 " gpu_id=%u",
           (uint64_t)devinfo.chip_id, g_chip_id, g_gpu_id);
   g_gmem_size = devinfo.gmem_sizebytes;

   uint64_t gmem_iova = 0;
   kgsl_getprop(fd, KGSL_PROP_UCHE_GMEM_VADDR, &gmem_iova, sizeof(gmem_iova));
   g_gmem_base = gmem_iova;

   g_highest_bank_bit = 0;
   kgsl_getprop(fd, KGSL_PROP_HIGHEST_BANK_BIT, &g_highest_bank_bit,
                sizeof(g_highest_bank_bit));

   if (kgsl_getprop(fd, KGSL_PROP_UCHE_TRAP_BASE, &g_uche_trap_base,
                    sizeof(g_uche_trap_base)))
      g_uche_trap_base = 0x1fffffffff000ull; /* known hardcoded fallback */

   /* Reserve the one global VBO covering the guest VA range and report its
    * base/size as va_start/va_size.  Keep it (and an fd to keep KGSL's
    * per-process memory alive) for the whole renderer lifetime; every context
    * binds into this same VBO.
    */
   if (kgsl_alloc_vbo(fd, &g_vbo_id, &g_va_start, &g_va_size))
      return -ENOTSUP;
   g_keeper_fd = dup(fd);
   if (g_keeper_fd < 0) {
      drm_err("dup keeper fd failed: %s", strerror(errno));
      return -ENOMEM;
   }

   /* KGSL supports a single priority band per drawctxt here; expose one ring.
    * (Priorities are encoded in the drawctxt flags but map to one timeline.)
    */
   g_nr_timelines = 1;

   /* Advertise a recent drm/msm uabi so the guest turnip enables the modern
    * code paths (userspace IOVA, FENCE_SN_IN).  There is no real msm kernel
    * behind us, but the guest gates features on these numbers.
    */
   capset->version_major = 1;
   capset->version_minor = 12;
   capset->version_patchlevel = 0;

   capset->wire_format_version = 2;
   capset->u.msm.has_cached_coherent = 1;
   capset->u.msm.priorities = g_nr_timelines;
   capset->u.msm.va_start = g_va_start;
   capset->u.msm.va_size = g_va_size;
   capset->u.msm.gpu_id = g_gpu_id;
   capset->u.msm.gmem_size = g_gmem_size;
   capset->u.msm.gmem_base = g_gmem_base;
   capset->u.msm.chip_id = g_chip_id;
   capset->u.msm.highest_bank_bit = g_highest_bank_bit;
   capset->u.msm.uche_trap_base = g_uche_trap_base;
   capset->u.msm.has_preemption = VIRTGPU_CAP_BOOL_FALSE;
   capset->u.msm.has_raytracing = VIRTGPU_CAP_BOOL_FALSE;

   drm_log("gpu_id=%u chip_id=0x%" PRIx64 " va_start=0x%" PRIx64
           " va_size=0x%" PRIx64 " gmem_size=%u hbb=%u",
           g_gpu_id, g_chip_id, g_va_start, g_va_size, g_gmem_size,
           g_highest_bank_bit);

   if (!g_va_size) {
      drm_log("no usable VA range");
      return -ENOTSUP;
   }

   /* Derive slice geometry from the VBO KGSL actually granted.  Aim for the
    * full KGSL_VA_MAX_SLICES bitmask width, but keep each slice >=
    * KGSL_VA_SLICE_MIN so a small VBO trades context count for a usable
    * per-context VA budget rather than handing turnip a slice too small to
    * allocate into. */
   {
      unsigned want = KGSL_VA_MAX_SLICES;
      uint64_t slice = g_va_size / want;
      if (slice < KGSL_VA_SLICE_MIN) {
         slice = KGSL_VA_SLICE_MIN;
         want = (unsigned)(g_va_size / slice);
      }
      if (want == 0) {
         drm_log("VA range 0x%" PRIx64 " too small for even one %lluGB slice",
                 g_va_size, (unsigned long long)(KGSL_VA_SLICE_MIN >> 30));
         return -ENOTSUP;
      }
      g_va_slice_size = slice;
      g_va_nslices = want;
      if (g_gpu_id == 725 && kgsl_diag_enabled())
         kgsl_diag_log("KGSL_DIAG va-slices=%u bytes_per_slice=%" PRIu64
                       " vbo_bytes=%" PRIu64 " import_probe_bytes=%" PRIu64,
                       want, slice, g_va_size,
                       (uint64_t)(g_va_size > (64ull << 30) ? A725_IMPORT_HEADROOM : 0));
      drm_log("VA slices: %u x %lluGB over VBO 0x%" PRIx64,
              g_va_nslices, (unsigned long long)(slice >> 30), g_va_size);
   }

   return 0;
}
