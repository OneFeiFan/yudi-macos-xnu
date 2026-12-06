/*
 * Native Darwin kernel backend for Turnip: talks to the NativeAdreno IOKit user client (NativeAdrenoABI.h, version 1).
 * Modelled on tu_knl_kgsl.cc (no libdrm) and tu_knl_drm_msm.cc (the client chooses GPU addresses).
 * SPDX-License-Identifier: MIT
 */

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#include <IOKit/IOKitLib.h>
#include <dispatch/dispatch.h>
#include <mach/mach.h>
#include <notify.h>
#include <libkern/OSCacheControl.h>

#include "NativeAdrenoABI.h"
#include "tu_knl_darwin_virtgpu.h"

#include "util/os_time.h"
#include "util/u_atomic.h"
#include "util/rb_tree.h"
#include "util/timespec.h"
#include "util/u_debug.h"
#include "util/u_vector.h"
#include "vk_util.h"

#include "tu_cmd_buffer.h"
#include "tu_cs.h"
#include "tu_shader.h"
#include "tu_darwin_ib_book.h"
#include "tu_darwin_private_commands.h"
#include "tu_device.h"
#include "tu_dynamic_rendering.h"
#include "tu_knl.h"
#include <os/log.h>
#include "tu_queue.h"
#include "tu_rmv.h"

#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <vector>

/* TU_DARWIN_CHECK_IBS: before a submission goes, every GPU address the command processor will follow from it -- an indirect buffer,
 * a draw state group, an index buffer, an indirect draw's arguments and count -- must lie in a BO that is live then, read from the
 * command streams as they stand (indirect buffers and draw states followed three levels deep, deduplicated by range and depth). 1 reports what does
 * not; 2 also refuses the submission (the device is lost) instead of letting the GPU fault on it. An Adreno 840 faulted with the CP
 * reading an indirect buffer, or the DDE an index or argument, at addresses no BO has (0x3f7ac000, 0x2a9c0000, 0, 0x14e1444c0):
 * whether such an address was in the stream when it was submitted, or came there after, is what this tells. */
static std::mutex dwc_lock;
static std::map<uint64_t, struct tu_bo *> dwc_bos;   /* by iova: every live BO */
static unsigned dwc_reported;

enum class dwc_invalid_kind {
   none,
   missing_root,
   root_handle_mismatch,
   invalid_header,
   truncated_command,
   indirect_buffer,
   draw_state,
   index_buffer,
   indirect_arguments,
   indirect_count,
   private_dependency,
};

static dwc_ib_book ib_book = {};

static bool
dwc_ib_process_enabled()
{
   static const bool enabled = [] {
      const char *name = getprogname();
      return name && (strcmp(name, "mediaanalysisd") == 0 || strcmp(name, "WindowServer") == 0);
   }();
   return enabled;
}

static bool
dwc_grow_witness_enabled()
{
   static const bool enabled = dwc_ib_process_enabled() &&
                               debug_get_bool_option("TU_DARWIN_GROW_WITNESS", false);
   return enabled;
}

static constexpr unsigned dwc_grow_previous_dword = 127;
static constexpr unsigned dwc_grow_previous_count = 4;
static constexpr uint32_t dwc_grow_previous_header = 0x408c1704;
static constexpr unsigned dwc_grow_target_dword =
   dwc_grow_previous_dword + 1 + dwc_grow_previous_count;

struct dwc_grow_emit_sample {
   uint64_t record_id;
   uint32_t word;
};

struct dwc_grow_witness {
   bool captured = false;
   uint32_t emitted;
   uint32_t before[dwc_grow_target_dword - dwc_grow_previous_dword + 1];
   uint32_t after[dwc_grow_target_dword - dwc_grow_previous_dword + 1];
};

/* Existing record IDs tie these observations to one GROW record under dwc_lock.
 * A collision drops the observation, without touching the lineage book. */
static dwc_grow_emit_sample &
dwc_grow_emit_slot(uint64_t record_id)
{
   static dwc_grow_emit_sample slots[4096];
   return slots[record_id % ARRAY_SIZE(slots)];
}

/* This probe is limited to the device-owned empty TES slot in WindowServer. */
static uint64_t
darwin_pipeline_witness_iova(const struct tu_device *dev)
{
   static const bool enabled = [] {
      const char *name = getprogname();
      return name && !strcmp(name, "WindowServer") &&
             debug_get_bool_option("TU_DARWIN_PIPELINE_WITNESS", false);
   }();
   if (!enabled || !dwv_native_bo_gpu_read_only_enabled() ||
       !dev->empty_tes || dev->empty_tes->state.size != 3)
      return 0;
   return dev->empty_tes->state.iova;
}

static constexpr size_t dwc_pipeline_witness_bytes = 128;

/* Copy scalars while the BO registry is locked; no stream or BO pointer
 * survives validation. A root lookup failure has no packet metadata. */
struct dwc_invalid {
   dwc_invalid_kind kind = dwc_invalid_kind::none;
   unsigned root_index = 0;
   unsigned level = 0;
   bool has_packet = false;
   uint32_t dword = 0;
   uint32_t header = 0;
   uint64_t stream_iova = 0;
   uint64_t address = 0;
   uint64_t bytes = 0;
   dwc_ib_lineage lineage = {};
   dwc_grow_witness grow_witness;
   bool pipeline_witness = false;
   uint8_t pipeline_before[dwc_pipeline_witness_bytes] = {};
   uint8_t pipeline_after[dwc_pipeline_witness_bytes] = {};
};

static int
darwin_check_mode(void)
{
   static const int mode = (int)debug_get_num_option("TU_DARWIN_CHECK_IBS", 0);
   return mode;
}

static bool
darwin_xnudrm_sync_ibs(void)
{
   static const bool enabled = debug_get_bool_option("TU_DARWIN_XNUDRM_SYNC_IBS", true);
   return enabled && dwv_uses_xnudrm();
}

static void
darwin_check_bo_live(struct tu_bo *bo, bool live)
{
   if ((!darwin_check_mode() && !darwin_xnudrm_sync_ibs()) || !bo->iova)
      return;
   std::lock_guard<std::mutex> guard(dwc_lock);
   if (dwc_ib_process_enabled())
      ib_book.invalidate(bo->darwin_handle);
   if (live) {
      dwc_bos[bo->iova] = bo;
      return;
   }
   auto it = dwc_bos.find(bo->iova);
   if (it != dwc_bos.end() && it->second == bo)
      dwc_bos.erase(it);
}

/* The live BO that holds [va, va + bytes), or NULL; with dwc_lock held. */
static struct tu_bo *
dwc_find(uint64_t va, uint64_t bytes)
{
   auto it = dwc_bos.upper_bound(va);
   if (it == dwc_bos.begin())
      return NULL;
   --it;
   struct tu_bo *bo = it->second;
   const uint64_t offset = va - bo->iova;
   return offset <= bo->size && bytes <= bo->size - offset ? bo : NULL;
}

void
tu_darwin_ib_note_record(const struct tu_cs_entry &entry, dwc_ib_source source)
{
   if (!dwc_ib_process_enabled() || !darwin_xnudrm_sync_ibs() || !entry.bo)
      return;

   std::lock_guard<std::mutex> guard(dwc_lock);
   const auto *bo = entry.bo;
   if (!bo->darwin_handle || !bo->map || entry.offset > bo->size ||
       entry.size > bo->size - entry.offset ||
       dwc_find(bo->iova + entry.offset, entry.size) != bo)
      return;
   const auto *words = (const uint32_t *)((const char *)bo->map + entry.offset);
   const uint32_t count = entry.size / sizeof(*words);
   ib_book.note(bo->darwin_handle, entry.offset, entry.size, source,
                dwc_ib_take_sample(words, count));
   if (source == dwc_ib_source::grow && count > dwc_grow_target_dword && dwc_grow_witness_enabled()) {
      const auto record = ib_book.lookup(bo->darwin_handle, entry.offset, entry.size);
      if (record.serial)
         dwc_grow_emit_slot(record.serial) = {record.serial, words[dwc_grow_target_dword]};
   }
}

void
tu_darwin_ib_note_reset(const struct tu_bo *bo)
{
   if (!dwc_ib_process_enabled() || !darwin_xnudrm_sync_ibs())
      return;

   std::lock_guard<std::mutex> guard(dwc_lock);
   ib_book.invalidate(bo->darwin_handle);
}

bool
tu_darwin_private_commands_enabled()
{
   static const bool enabled = debug_get_bool_option("TU_DARWIN_PRIVATE_COMMANDS", true);
   return enabled && darwin_xnudrm_sync_ibs() && dwv_native_bo_gpu_read_only_enabled();
}

static bool
darwin_private_command_access(tu_darwin_gpu_access access)
{
   return access == tu_darwin_gpu_access::private_grow ||
          access == tu_darwin_gpu_access::private_empty_tes ||
          access == tu_darwin_gpu_access::private_pipeline;
}

static bool
darwin_private_command_bo(const struct tu_bo *bo)
{
   return darwin_private_command_access(bo->darwin_gpu_access);
}

#include "tu_darwin_pipeline_commands.inc"

class darwin_command_batch {
   struct span {
      struct tu_bo *bo;
      uint64_t offset;
      size_t size;
   };

   struct tu_device *const dev;
   std::vector<struct tu_bo *> retained;
   std::vector<span> spans;

public:
   explicit darwin_command_batch(struct tu_device *dev_) : dev(dev_) {}
   ~darwin_command_batch()
   {
      for (auto *bo : retained)
         tu_bo_finish(dev, bo);
   }

   bool add(struct tu_bo *bo, uint64_t iova, size_t size)
   {
      uint64_t offset = iova - bo->iova;
      if (!bo->map || !size || (offset | size) % sizeof(uint32_t) ||
          offset > bo->size || size > bo->size - offset)
         return false;
      if (darwin_private_commands::from_recording(bo->map)->owner != dev)
         return false;
      if (std::find(retained.begin(), retained.end(), bo) == retained.end()) {
         int32_t refs = p_atomic_read(&bo->refcnt);
         do {
            if (refs <= 0 || refs == INT32_MAX)
               return false;
            const int32_t old = p_atomic_cmpxchg(&bo->refcnt, refs, refs + 1);
            if (old == refs)
               break;
            refs = old;
         } while (true);
         retained.push_back(bo);
      }

      spans.push_back({bo, offset, size});
      return true;
   }

   VkResult publish();

   void submitted(uint64_t fence)
   {
      for (auto *bo : retained)
         darwin_private_commands::from_recording(bo->map)->last_fence = fence;
   }
};

/* A shallower visit covers more descendants. In the upload path, do not
 * silently truncate the transitive closure at the legacy diagnostic depth. */
static constexpr unsigned dwc_max_level = 3;
static constexpr unsigned dwc_publish_max_level = 16;

class dwc_seen_streams {
   struct coverage {
      uint32_t dwords[dwc_publish_max_level + 1] = {};
   };
   std::map<uint64_t, coverage> by_start;

public:
   bool visit(uint64_t iova, uint32_t count, unsigned level, unsigned max_level)
   {
      auto &covered = by_start[iova].dwords;
      if (covered[level] >= count)
         return false;

      for (unsigned deeper = level; deeper <= max_level; ++deeper) {
         if (covered[deeper] < count)
            covered[deeper] = count;
      }
      return true;
   }
};

static unsigned
dwc_scan(const uint32_t *dw, uint32_t count, uint64_t iova, unsigned level,
         dwc_seen_streams &seen, bool sync_ibs, unsigned root_index, dwc_invalid &first_invalid,
         dwc_ib_lineage *lineage, uint64_t pipeline_witness_iova,
         struct tu_bo *stream_bo, darwin_command_batch *uploads)
{
   const auto max_level = uploads ? dwc_publish_max_level : dwc_max_level;
   if (!seen.visit(iova, count, level, max_level))
      return 0;

   const bool private_commands = darwin_private_command_bo(stream_bo);

   /* The CPU view of the XnuDrm DMA buffer is cached. Publish the submitted
    * bytes before KGSL lets the command processor fetch them. The display
    * path also fetches nested IBs and the command streams in draw state. */
   if (lineage)
      lineage->pre_flush = dwc_ib_take_sample(dw, count);
   uint8_t pipeline_before[dwc_pipeline_witness_bytes];
   const bool sample_pipeline =
      pipeline_witness_iova && iova == pipeline_witness_iova && level == 2 &&
      count == 3 && sync_ibs && lineage && first_invalid.kind == dwc_invalid_kind::none &&
      lineage->offset == 128 && lineage->pre_flush.mask && lineage->pre_flush.words[0] == 0 &&
      lineage->recorded.sample.mask && lineage->recorded.sample.words[0] == 0x48a00302 &&
      lineage->recorded.generation == lineage->validation_generation &&
      dwc_find(iova, dwc_pipeline_witness_bytes);
   if (sample_pipeline)
      memcpy(pipeline_before, dw, sizeof(pipeline_before));
   dwc_grow_witness grow;
   const bool grow_candidate =
      !private_commands && level == 0 && sync_ibs && lineage && count > dwc_grow_target_dword &&
      first_invalid.kind == dwc_invalid_kind::none && lineage->recorded.serial &&
      lineage->recorded.source == dwc_ib_source::grow &&
      lineage->recorded.generation == lineage->validation_generation &&
      lineage->recorded.serial == lineage->validation_record_id && dwc_grow_witness_enabled();
   if (grow_candidate) {
      const auto &emitted = dwc_grow_emit_slot(lineage->recorded.serial);
      if (emitted.record_id == lineage->recorded.serial) {
         grow.captured = true;
         grow.emitted = emitted.word;
         memcpy(grow.before, dw + dwc_grow_previous_dword, sizeof(grow.before));
      }
   }
   if (sync_ibs && !private_commands)
      sys_dcache_flush(const_cast<uint32_t *>(dw), (size_t)count * sizeof(*dw));
   if (grow.captured)
      memcpy(grow.after, dw + dwc_grow_previous_dword, sizeof(grow.after));
   if (lineage)
      lineage->post_flush = dwc_ib_take_sample(dw, count);

   unsigned bad = 0;
   bool previous_present = false;
   uint32_t previous_dword = 0, previous_header = 0, previous_count = 0;
   auto report = [&](dwc_invalid_kind kind, const char *what, uint32_t at, uint32_t header,
                     uint64_t va, uint64_t bytes, uint64_t checked_bytes) {
      ++bad;
      if (first_invalid.kind == dwc_invalid_kind::none) {
         first_invalid = {kind, root_index, level, true, at, header, iova, va, checked_bytes};
         if (lineage) {
            first_invalid.lineage = *lineage;
            first_invalid.lineage.previous_present = previous_present;
            first_invalid.lineage.previous_dword = previous_dword;
            first_invalid.lineage.previous_header = previous_header;
            first_invalid.lineage.previous_count = previous_count;
         }
         if (grow.captured && kind == dwc_invalid_kind::invalid_header &&
             at == dwc_grow_target_dword && previous_present &&
             previous_dword == dwc_grow_previous_dword &&
             previous_header == dwc_grow_previous_header &&
             previous_count == dwc_grow_previous_count)
            first_invalid.grow_witness = grow;
         if (sample_pipeline && kind == dwc_invalid_kind::invalid_header && at == 0 && header == 0) {
            first_invalid.pipeline_witness = true;
            memcpy(first_invalid.pipeline_before, pipeline_before, sizeof(pipeline_before));
            memcpy(first_invalid.pipeline_after, dw, sizeof(first_invalid.pipeline_after));
         }
      }
      if (dwc_reported++ >= 20)
         return;
      auto near = dwc_bos.upper_bound(va);
      struct tu_bo *below = near == dwc_bos.begin() ? NULL : std::prev(near)->second;
      struct tu_bo *above = near == dwc_bos.end() ? NULL : near->second;
      mesa_loge("TU_DARWIN_CHECK_IBS: %s at 0x%" PRIx64 " (+0x%" PRIx64 " bytes) has no live BO: packet at dword %u of the level-%u "
                "stream at 0x%" PRIx64 ", header 0x%08x; nearest BOs [0x%" PRIx64 " +0x%" PRIx64 " %s] and [0x%" PRIx64 " %s]",
                what, va, bytes, at, level, iova, header, below ? below->iova : 0, below ? below->size : 0,
                below && below->name ? below->name : "-", above ? above->iova : 0, above && above->name ? above->name : "-");
   };
   const size_t stream_bytes = (size_t)count * sizeof(*dw);
   const bool sealed = stream_bo->darwin_gpu_access != tu_darwin_gpu_access::private_pipeline ||
      darwin_private_commands::from_recording(stream_bo->map)->was_recorded(iova - stream_bo->iova, stream_bytes);
   if (stream_bo->darwin_gpu_access == tu_darwin_gpu_access::shared_pipeline ||
       (private_commands && (!sealed || !uploads || !uploads->add(stream_bo, iova, stream_bytes)))) {
      report(dwc_invalid_kind::private_dependency, "unavailable private command stream", 0, 0,
             iova, (size_t)count * sizeof(*dw), (size_t)count * sizeof(*dw));
      return bad;
   }

   auto follow = [&](dwc_invalid_kind kind, const char *what, uint32_t at, uint32_t header,
                     uint64_t va, uint32_t dwords) {
      const uint64_t bytes = (uint64_t)dwords * 4;
      struct tu_bo *bo = dwc_find(va, bytes);
      if (!bo) {
         report(kind, what, at, header, va, bytes, bytes);
         return;
      }
      if (darwin_private_command_bo(bo) && !bo->map && bytes) {
         report(dwc_invalid_kind::private_dependency, "unmapped private command dependency", at, header,
                va, bytes, bytes);
         return;
      }
      if (uploads && level == max_level && bo->map && bytes) {
         report(dwc_invalid_kind::private_dependency, "command publication depth exceeded", at, header,
                va, bytes, bytes);
         return;
      }
      if (level < max_level && bo->map && (!uploads || bytes)) {
         dwc_ib_lineage child = {};
         if (lineage && first_invalid.kind == dwc_invalid_kind::none) {
            child.captured = true;
            child.handle = bo->darwin_handle;
            child.offset = va - bo->iova;
            child.bytes = bytes;
            child.validation_generation = ib_book.generation(child.handle);
            child.recorded = ib_book.lookup(child.handle, child.offset, child.bytes);
            child.validation_record_id = child.recorded.serial;
            child.parent_stream = iova;
            child.parent_dword = at;
            child.parent_header = header;
         }
         bad += dwc_scan((const uint32_t *)((const char *)bo->map + (va - bo->iova)),
                         dwords, va, level + 1, seen, sync_ibs, root_index, first_invalid,
                         child.captured ? &child : nullptr, pipeline_witness_iova, bo, uploads);
      }
   };
   for (uint32_t i = 0; i < count;) {
      const uint32_t header = dw[i];
      uint32_t n;
      if ((header & 0xf0000000) == CP_TYPE4_PKT) {
         n = header & 0x7f;
      } else if ((header & 0xf0000000) == CP_TYPE7_PKT) {
         n = header & 0x3fff;
      } else {
         report(dwc_invalid_kind::invalid_header, "no packet", i, header, iova + (uint64_t)i * 4,
                header, sizeof(header));  /* Retain the legacy stderr size field. */
         return bad;   /* nothing below is read as one */
      }
      if (i + 1 + n > count) {
         if (sync_ibs) {
            const uint64_t bytes = (uint64_t)(n + 1) * 4;
            report(dwc_invalid_kind::truncated_command, "truncated command", i, header,
                   iova + (uint64_t)i * 4, bytes, bytes);
         }
         return bad;
      }
      const uint32_t *p = dw + i + 1;
      auto addr = [&](unsigned k) { return (uint64_t)p[k] | ((uint64_t)p[k + 1] << 32); };
      auto check = [&](dwc_invalid_kind kind, const char *what, uint64_t va, uint64_t bytes) {
         const uint64_t checked_bytes = bytes ? bytes : 1;
         const struct tu_bo *target = dwc_find(va, checked_bytes);
         if (!target)
            report(kind, what, i, header, va, bytes, checked_bytes);
         else if (darwin_private_command_bo(target))
            report(dwc_invalid_kind::private_dependency, "unexpected private command data reference", i, header,
                   va, bytes, checked_bytes);
      };
      if ((header & 0xf0000000) == CP_TYPE7_PKT) {
         switch ((header >> 16) & 0x7f) {
         case CP_INDIRECT_BUFFER:
         case CP_INDIRECT_BUFFER_CHAIN:
            if (n >= 3)
               follow(dwc_invalid_kind::indirect_buffer, "indirect buffer", i, header, addr(0), p[2] & 0xfffff);
            break;
         case CP_SET_DRAW_STATE:
            for (uint32_t g = 0; g + 2 < n; g += 3) {
               const uint32_t d0 = p[g], dwords = d0 & CP_SET_DRAW_STATE__0_COUNT__MASK;
               if (!dwords || (d0 & (CP_SET_DRAW_STATE__0_DISABLE | CP_SET_DRAW_STATE__0_DISABLE_ALL_GROUPS |
                                     CP_SET_DRAW_STATE__0_LOAD_IMMED)))
                  continue;
               follow(dwc_invalid_kind::draw_state, "draw state", i, header, addr(g + 1), dwords);
            }
            break;
         case CP_DRAW_INDX_OFFSET:
            if (n >= 7 && p[6])   /* no index fetch past max_index_count 0 */
               check(dwc_invalid_kind::index_buffer, "index buffer", addr(4), 0);
            break;
         case CP_DRAW_INDIRECT_MULTI:
            if (n == 6) {
               check(dwc_invalid_kind::indirect_arguments, "indirect arguments", addr(3), 0);
            } else if (n == 8) {
               check(dwc_invalid_kind::indirect_arguments, "indirect arguments", addr(3), 0);
               check(dwc_invalid_kind::indirect_count, "indirect count", addr(5), 4);
            } else if (n == 9) {
               if (p[5])
                  check(dwc_invalid_kind::index_buffer, "index buffer", addr(3), 0);
               check(dwc_invalid_kind::indirect_arguments, "indirect arguments", addr(6), 0);
            } else if (n == 11) {
               if (p[5])
                  check(dwc_invalid_kind::index_buffer, "index buffer", addr(3), 0);
               check(dwc_invalid_kind::indirect_arguments, "indirect arguments", addr(6), 0);
               check(dwc_invalid_kind::indirect_count, "indirect count", addr(8), 4);
            }
            break;
         default:
            break;
         }
      }
      if (lineage) {
         previous_present = true;
         previous_dword = i;
         previous_header = header;
         previous_count = n;
      }
      i += 1 + n;
   }
   return bad;
}

/* 'NTNL': first word of a tunnelled call, as served by the driver (NativeAdrenoPublish.cpp). */
#define DW_TUNNEL_MAGIC 0x4e544e4cu

/* The transport, fences and GPU address space belong to one connection.
 * Every live device and temporary enumeration probe holds a reference. */
static pthread_mutex_t dw_lifetime_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned dw_users;
static struct {
   io_connect_t conn;
   bool open;
   pthread_mutex_t lock;
   /* Fences of the submissions still possibly in flight, oldest first (the kernel keeps at most eight jobs). */
   uint64_t inflight[8];
   unsigned inflight_count;
   /* Transport. On the tablet a sandboxed process (the Metal plugin inside SpringBoard) reaches the driver through the AGX accelerator
    * service with open type 0x4147, and the sandbox profile decides which external-method selector numbers are admitted, so every ABI
    * method travels as {magic, method, payload} through one admitted selector (the same tunnel the plugin's own test uses). Direct
    * selectors (selector = ABI method) stay available for an unrestricted process that opens NativeAdrenoGpuPublished. */
   bool tunnel;
   uint32_t selector;
   /* Every method served over the guest's virtio GPU instead (tu_knl_darwin_virtgpu.cc). */
   bool virtgpu;
   uint64_t last_fence;
   NativeAdrenoAbiDeviceInfo info;
   NativeAdrenoAbiParams params;
} dw = { .lock = PTHREAD_MUTEX_INITIALIZER };

/* Preserve the native handle, CPU view and IOVA until the captured ring fence
 * actually completed. An unrelated later submission never extends this lease.
 * The queue grows with what is waiting; destruction never waits. */
struct darwin_retired_bo {
   uint64_t handle, iova, size;
   void *mapping;
   uint64_t fence;
   uint32_t token;
   bool cacheable;
   tu_darwin_gpu_access gpu_access;
};

/* A freed BO whose fence completed stays whole (kernel handle, GPU mapping, CPU lease) in a size-class cache and is handed to the next
 * allocation of its class: one BoAlloc + BoMap (the SMMU table update, about a millisecond) and one BoFree + unmap saved per reuse.
 * Classes are the size rounded up to a quarter of its power of two (4 KiB steps up to 16 KiB). Replayable BOs (client addresses) and
 * host imports never enter it. */
/* No byte or entry limit: as Metal's own resource cache does, the cache gives everything back when the system reports memory pressure
 * (DISPATCH_SOURCE_TYPE_MEMORYPRESSURE, warning or critical, the signal Apple's frameworks purge on) and when an allocation or a GPU range
 * cannot be had (then the allocation is tried again). */
static volatile uint32_t darwin_memory_pressure;   /* bumped by the memory-pressure source; each device flushes once per change */
enum class darwin_cache_class {
   ordinary,
   small,
   video_shadow,
};

struct darwin_cached_bo {
   uint64_t handle, iova, size, stamp;
   void *mapping;
   uint32_t token;
   tu_darwin_gpu_access gpu_access;
   darwin_cache_class storage_class;
   uint64_t cached_ns;
};
struct darwin_bo_cache_stats {
   uint64_t lookups, hits, inserts, evictions, flushes, bytes_peak;
   uint64_t small_lookups, small_hits, small_evictions;   /* of BOs in the small budget (darwin_small) */
};

/* The GPU address space as two red-black trees over the free holes (Mesa's rb_tree, the same algorithm as XNU's libkern/tree.h): by
 * address, to find a hole's neighbours when a range is freed and merge them, and by (size, address), to find the smallest hole that
 * fits an allocation. Allocation, free and merge are all O(log n) in the number of holes; the heap it replaces (a list of holes) was
 * walked from its head on every free and every allocation. */
struct darwin_va_hole {
   struct rb_node by_address, by_size;
   uint64_t start, size;
};
struct darwin_va {
   struct rb_tree address, size;
   bool seeded;
   uint64_t holes, allocs, frees, merges;
   uint64_t used;   /* bytes handed out */
};

/* This records existing observations; it never scans or polls another fence. */
struct darwin_bomap_witness {
   uint64_t start_ns;
   uint64_t backing;
   uint64_t ready_bytes;
   uint64_t fence_pending_bytes;
   unsigned queued;
   unsigned pending_after;
   unsigned cache_after;
   unsigned ready;
   unsigned fence_pending;
   unsigned exact_ready;
   unsigned exact_deferred;
   unsigned exact_mapped;
   tu_darwin_gpu_access gpu_access;
   bool need_mapping;
   bool cacheable;
   bool pressure_paused;
   bool captured;
};

struct darwin_retire_state {
   pthread_mutex_t lock;
   struct darwin_retired_bo *entries;   /* a ring of `capacity` records, grown when full */
   unsigned capacity, head, count;
   unsigned pressure_scan_cursor;
   VkResult failure;
   bool submit_loss_reported;
   uint64_t enqueued, reaped, pressure_waits;
   struct darwin_cached_bo *cache;
   unsigned cache_count, cache_capacity;
   uint64_t cache_bytes, cache_stamp;
   uint64_t small_bytes;   /* of cache_bytes, those of BOs in the small budget */
   uint64_t video_shadow_bytes;
   uint32_t pressure_seen;
   struct darwin_bo_cache_stats cache_stats;
   dispatch_queue_t trim_queue;
   dispatch_source_t trim_timer, pressure_wake;
   struct tu_device *trim_device;
   uint64_t idle_evicted, idle_reaped;
   uint64_t trim_due_ns, idle_trim_ns, pressure_trim_ns;
   uint64_t pressure_evicted, pressure_evicted_bytes;
   uint64_t pressure_reaped, pressure_reaped_bytes, pressure_report_ns;
   uint32_t host_epoch_seen; /* atomic reads; updated with lock held */
   int pressure_token;
   bool trim_stopping, pressure_relayed;
   /* Under lock. Emit first no-match and first compatible-deferred failure. */
   bool bomap_witness_no_match, bomap_witness_match;
};
/* Publish a new host epoch once per process. Each device that observes it
 * also schedules its own trim, without waiting for the notification relay. */
static constexpr char darwin_pressure_notification[] = "org.xnulinux.turnip.host-pressure";
static constexpr uint64_t darwin_pressure_hold_ns = 2000000000ull;
static constexpr uint64_t darwin_pressure_cold_ns = 250000000ull;
static constexpr uint64_t darwin_pressure_batch_ns = 20000000ull;
static constexpr unsigned darwin_pressure_release_limit = 4;
static constexpr unsigned darwin_pressure_inspect_limit = 8;
static pthread_mutex_t darwin_host_pressure_lock = PTHREAD_MUTEX_INITIALIZER;
static std::atomic<uint32_t> darwin_host_epoch;
static std::atomic<uint64_t> darwin_pressure_until_ns;
static dispatch_source_t darwin_pressure_relay;
static int darwin_pressure_publish_token;

static bool
darwin_newer_pressure_epoch(uint32_t epoch, uint32_t seen)
{
   const uint32_t delta = (epoch - seen) & 0x7fffffffu;
   return epoch && (!seen || (delta && delta < 0x40000000u));
}

static bool
darwin_record_host_pressure(uint32_t epoch)
{
   if (!darwin_newer_pressure_epoch(epoch, darwin_host_epoch.load(std::memory_order_acquire)))
      return false;

   pthread_mutex_lock(&darwin_host_pressure_lock);
   const bool publish =
      darwin_newer_pressure_epoch(epoch, darwin_host_epoch.load(std::memory_order_relaxed));
   if (publish) {
      /* A device may wake on this epoch before the first observer posts the
       * process relay. Publish the pressure window before exposing the epoch. */
      const uint64_t expiry = os_time_get_nano() + darwin_pressure_hold_ns;
      darwin_pressure_until_ns.store(expiry, std::memory_order_release);
      darwin_host_epoch.store(epoch, std::memory_order_release);
   }
   pthread_mutex_unlock(&darwin_host_pressure_lock);
   return publish;
}

static void
darwin_publish_host_pressure(void *)
{
   const uint32_t epoch = darwin_host_epoch.load(std::memory_order_relaxed);
   uint64_t posted = 0;
   if (notify_get_state(darwin_pressure_publish_token, &posted) == NOTIFY_STATUS_OK &&
       darwin_newer_pressure_epoch(epoch, uint32_t(posted)) &&
       notify_set_state(darwin_pressure_publish_token, epoch) == NOTIFY_STATUS_OK)
      notify_post(darwin_pressure_notification);
}

static void
darwin_start_pressure_relay(void)
{
   if (notify_register_check(darwin_pressure_notification, &darwin_pressure_publish_token) != NOTIFY_STATUS_OK)
      return;
   darwin_pressure_relay = dispatch_source_create(DISPATCH_SOURCE_TYPE_DATA_ADD, 0, 0,
                                                  dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
   if (!darwin_pressure_relay) {
      notify_cancel(darwin_pressure_publish_token);
      return;
   }
   dispatch_source_set_event_handler_f(darwin_pressure_relay, darwin_publish_host_pressure);
   dispatch_activate(darwin_pressure_relay);
}

static void
darwin_observe_host_pressure(void *context, uint32_t epoch)
{
   auto *retire = static_cast<struct darwin_retire_state *>(context);
   if (!epoch || !retire->pressure_wake)
      return;

   const bool publish = darwin_record_host_pressure(epoch);
   if (darwin_newer_pressure_epoch(epoch, p_atomic_read_relaxed(&retire->host_epoch_seen)))
      dispatch_source_merge_data(retire->pressure_wake, 1);
   if (publish && darwin_pressure_relay)
      dispatch_source_merge_data(darwin_pressure_relay, 1);
}

static pthread_mutex_t darwin_va_lock = PTHREAD_MUTEX_INITIALIZER;
static struct darwin_va dw_va;

static uint64_t
darwin_va_hole_count(void)
{
   pthread_mutex_lock(&darwin_va_lock);
   const uint64_t holes = dw_va.holes;
   pthread_mutex_unlock(&darwin_va_lock);
   return holes;
}

static struct darwin_retire_state *darwin_stats_state;   /* protected by dw_lifetime_lock */

extern "C" __attribute__((visibility("default"))) void tu_darwin_bo_cache_stats(uint64_t out[8]);
extern "C" __attribute__((visibility("default"))) void
tu_darwin_bo_cache_stats(uint64_t out[8])
{
   memset(out, 0, 8 * sizeof(uint64_t));
   pthread_mutex_lock(&dw_lifetime_lock);
   struct darwin_retire_state *retire = darwin_stats_state;
   if (!retire) {
      pthread_mutex_unlock(&dw_lifetime_lock);
      return;
   }
   pthread_mutex_lock(&retire->lock);
   out[0] = retire->cache_stats.lookups;
   out[1] = retire->cache_stats.hits;
   out[2] = retire->cache_stats.inserts;
   out[3] = retire->cache_stats.evictions;
   out[4] = retire->cache_stats.flushes;
   out[5] = retire->cache_bytes;
   out[6] = retire->cache_stats.bytes_peak;
   pthread_mutex_unlock(&retire->lock);
   out[7] = darwin_va_hole_count();
   pthread_mutex_unlock(&dw_lifetime_lock);
}

static kern_return_t
dw_call(uint32_t method, const void *in, size_t in_size, void *out,
        size_t out_size, uint32_t *pressure_epoch = nullptr,
        dwv_bo_access gpu_access = dwv_bo_access::ordinary,
        const dwv_pressure_observer *observer = nullptr)
{
   if (dw.virtgpu)
      return dwv_call(method, in, in_size, out, out_size, pressure_epoch, gpu_access, observer);
   size_t out_bytes = out_size;
   if (!dw.tunnel)
      return IOConnectCallStructMethod(dw.conn, method, in, in_size, out_size ? out : NULL,
                                       out_size ? &out_bytes : NULL);
   uint8_t buffer[8 + sizeof(NativeAdrenoAbiSubmit)];
   if (in_size > sizeof(NativeAdrenoAbiSubmit))
      return kIOReturnBadArgument;
   const uint32_t header[2] = {DW_TUNNEL_MAGIC, method};
   memcpy(buffer, header, sizeof(header));
   if (in_size)
      memcpy(buffer + sizeof(header), in, in_size);
   return IOConnectCallStructMethod(dw.conn, dw.selector, buffer, sizeof(header) + in_size, out_size ? out : NULL,
                                    out_size ? &out_bytes : NULL);
}

/* Finds an admitted selector: the driver answers a tunnel probe (method 0xffffffff) with success for every selector the sandbox lets through. */
static bool
dw_probe_selector(void)
{
   const uint32_t header[2] = {DW_TUNNEL_MAGIC, 0xffffffffu};
   for (uint32_t s = 0; s < 256; s++) {
      if (IOConnectCallStructMethod(dw.conn, s, header, sizeof(header), NULL, NULL) == KERN_SUCCESS) {
         dw.selector = s;
         return true;
      }
   }
   return false;
}

/* TU_DARWIN_VIRTGPU=1: a DRM native context of the guest's virtio GPU instead of the KGSL proxy; the same facts come back. */
static VkResult
dw_open_virtgpu(struct tu_instance *instance)
{
   kern_return_t kr = dwv_open();
   dw.virtgpu = kr == KERN_SUCCESS;
   if (kr == KERN_SUCCESS)
      kr = dw_call(NativeAdrenoMethodQuery, NULL, 0, &dw.params, sizeof(dw.params));
   if (kr == KERN_SUCCESS)
      kr = dw_call(NativeAdrenoMethodGetDeviceInfo, NULL, 0, &dw.info, sizeof(dw.info));
   if (kr != KERN_SUCCESS) {
      if (dw.virtgpu)
         dwv_close();
      dw.virtgpu = false;
      return vk_startup_errorf(instance, VK_ERROR_INITIALIZATION_FAILED, "virtio-gpu DRM context failed: 0x%x", kr);
   }
   dw.open = true;
   dw.inflight_count = 0;
   dw.last_fence = 0;
   return VK_SUCCESS;
}

static VkResult
dw_open_connection(struct tu_instance *instance)
{
   if (dwv_enabled())
      return dw_open_virtgpu(instance);
   /* TU_DARWIN_SERVICE names the IOKit service (default: the AGX accelerator the original Metal discovery finds), TU_DARWIN_OPEN_TYPE its open
    * type (default 0x4147, the type the driver serves to the plugin). NativeAdrenoGpuPublished with type 0 is the unsandboxed direct form. */
   const char *service_name = getenv("TU_DARWIN_SERVICE");
   if (!service_name || !*service_name)
      service_name = "IOAcceleratorES";
   const char *type_text = getenv("TU_DARWIN_OPEN_TYPE");
   uint32_t open_type = type_text && *type_text ? (uint32_t)strtoul(type_text, NULL, 0) : 0x4147u;
   const bool direct = !strcmp(service_name, "NativeAdrenoGpuPublished");
   if (direct && !(type_text && *type_text))
      open_type = 0;
   io_service_t service = IOServiceGetMatchingService(
      kIOMainPortDefault, IOServiceMatching(service_name));
   if (!service)
      return VK_ERROR_INCOMPATIBLE_DRIVER;

   kern_return_t kr = IOServiceOpen(service, mach_task_self(), open_type, &dw.conn);
   IOObjectRelease(service);
   if (kr != KERN_SUCCESS) {
      return vk_startup_errorf(instance, VK_ERROR_INITIALIZATION_FAILED,
                               "IOServiceOpen(%s, 0x%x) failed: 0x%x", service_name, open_type, kr);
   }
   dw.tunnel = !direct;
   if (dw.tunnel && !dw_probe_selector()) {
      IOServiceClose(dw.conn);
      dw.conn = 0;
      return vk_startup_errorf(instance, VK_ERROR_INITIALIZATION_FAILED, "no external-method selector is admitted for this process");
   }

   kr = dw_call(NativeAdrenoMethodQuery, NULL, 0, &dw.params, sizeof(dw.params));
   if (kr == KERN_SUCCESS && dw.params.abi_version != NativeAdrenoAbiVersion)
      kr = kIOReturnUnsupported;
   if (kr == KERN_SUCCESS)
      kr = dw_call(NativeAdrenoMethodGetDeviceInfo, NULL, 0, &dw.info, sizeof(dw.info));
   if (kr != KERN_SUCCESS) {
      IOServiceClose(dw.conn);
      dw.conn = 0;
      return vk_startup_errorf(instance, VK_ERROR_INITIALIZATION_FAILED,
                               "NativeAdreno query failed: 0x%x", kr);
   }
   dw.open = true;
   dw.inflight_count = 0;
   dw.last_fence = 0;
   return VK_SUCCESS;
}

static void
dw_close_connection(void)
{
   if (dw.open) {
      if (dw.virtgpu)
         dwv_close();
      else
         IOServiceClose(dw.conn);
      dw.conn = 0;
      dw.open = false;
      dw.virtgpu = false;
   }
}

static VkResult
dw_get_connection(struct tu_instance *instance)
{
   pthread_mutex_lock(&dw_lifetime_lock);
   VkResult result = dw_users ? VK_SUCCESS : dw_open_connection(instance);
   if (result == VK_SUCCESS)
      ++dw_users;
   pthread_mutex_unlock(&dw_lifetime_lock);
   return result;
}

static VkResult
dw_status_to_vk(struct tu_device *dev, kern_return_t kr, const char *what)
{
   if (kr == KERN_SUCCESS)
      return VK_SUCCESS;
   if (kr == kIOReturnTimeout)
      return VK_TIMEOUT;
   return vk_device_set_lost(&dev->vk, "%s failed: 0x%x", what, kr);
}

/* Waits for a fence in short kernel waits so the connection lock is never held for long. */
static VkResult
dw_wait_fence_raw(struct tu_device *dev, uint64_t fence, uint64_t abs_timeout_ns)
{
   for (;;) {
      uint64_t now = os_time_get_nano();
      /* The rest of the wait, at most 100 ms a call: the kernel sleeps between fence interrupts until the fence or the
       * timeout. One 1 ms slice a call made a frame's wait several IOKit calls (i553: 258682 waits in 166 s, 97 % timed out). */
      uint64_t slice = 100000000; /* 100 ms */
      if (abs_timeout_ns != UINT64_MAX)
         slice = abs_timeout_ns > now ? MIN2(abs_timeout_ns - now, slice) : 0;
      NativeAdrenoAbiWaitFence req = {.fence = fence, .timeout_ns = slice};
      kern_return_t kr = dw_call(NativeAdrenoMethodWaitFence, &req, sizeof(req), NULL, 0);
      if (kr == KERN_SUCCESS)
         return VK_SUCCESS;
      if (kr != kIOReturnTimeout)
         return dw_status_to_vk(dev, kr, "wait fence");
      if (slice == 0)
         return VK_TIMEOUT;
      if (abs_timeout_ns != UINT64_MAX && os_time_get_nano() >= abs_timeout_ns)
         return VK_TIMEOUT;
   }
}

VkResult
darwin_command_batch::publish()
{
   for (const auto &range : spans) {
      auto *store = darwin_private_commands::from_recording(range.bo->map);
      const auto comparison = store->compare(range.offset, range.size);
      if (comparison == darwin_private_commands::comparison::same)
         continue;

      if (comparison == darwin_private_commands::comparison::overlaps && store->last_fence) {
         const VkResult result = dw_wait_fence_raw(dev, store->last_fence, UINT64_MAX);
         if (result != VK_SUCCESS)
            return result;
         store->last_fence = 0;
      }

      /* A failed upload may already have written some of the range. */
      store->forget(range.offset, range.size);
      const auto result = dwv_publish_command_bytes(range.bo->darwin_handle, range.offset,
                                                   store->recording() + range.offset, range.size);
      if (result != KERN_SUCCESS) {
         os_log_error(OS_LOG_DEFAULT,
                      "YUDI_DARWIN_COMMAND_PUBLISH_FAILED handle=0x%llx offset=%llu bytes=%llu status=0x%x",
                      (unsigned long long)range.bo->darwin_handle, (unsigned long long)range.offset,
                      (unsigned long long)range.size, result);
         return vk_device_set_lost(&dev->vk, "Darwin command publication failed: 0x%x", result);
      }
      store->remember(range.offset, range.size);
      const auto access = range.bo->darwin_gpu_access;
      const unsigned bit = access == tu_darwin_gpu_access::private_pipeline ? 4 :
                           access == tu_darwin_gpu_access::private_empty_tes ? 2 : 1;
      const char *role = bit == 4 ? "pipeline" : bit == 2 ? "empty-tes" : "grow";
      static std::atomic<unsigned> reported{0};
      if (!(reported.load(std::memory_order_relaxed) & bit) &&
          !(reported.fetch_or(bit, std::memory_order_relaxed) & bit)) {
         os_log(OS_LOG_DEFAULT,
                "YUDI_DARWIN_COMMAND_PUBLISHED role=%{public}s handle=0x%llx iova=0x%llx offset=%llu bytes=%llu",
                role, (unsigned long long)range.bo->darwin_handle,
                (unsigned long long)range.bo->iova, (unsigned long long)range.offset,
                (unsigned long long)range.size);
      }

   }
   return VK_SUCCESS;
}

static VkResult darwin_collect_retired(struct tu_device *dev,
                                       struct darwin_bomap_witness *witness = nullptr);

static VkResult
dw_wait_fence_locked_free(struct tu_device *dev, uint64_t fence, uint64_t abs_timeout_ns)
{
   VkResult result = dw_wait_fence_raw(dev, fence, abs_timeout_ns);
   /* Fence observation is also a retirement opportunity, so a quiet application
    * need not allocate another BO to release completed deferred storage. */
   return result == VK_SUCCESS ? darwin_collect_retired(dev) : result;
}

static VkResult
darwin_queue_wait_fence(struct tu_queue *queue, uint32_t fence, uint64_t timeout_ns)
{
   uint64_t abs = timeout_ns == UINT64_MAX ? UINT64_MAX : os_time_get_nano() + timeout_ns;
   return dw_wait_fence_locked_free(queue->device, fence, abs);
}

static int
darwin_submitqueue_new(struct tu_device *dev, struct tu_queue *queue)
{
   /* The kernel client has queue 0 from open(); every submission rides the one shared ring. Through the virtio GPU that ring is
    * at the host's default priority, and a queue made with a higher global priority raises it for the process. */
   queue->msm_queue_id = 0;
   if (dwv_enabled()) {
      dwv_set_priority(queue->priority);
      if (queue->global_priority >= VK_QUEUE_GLOBAL_PRIORITY_HIGH_KHR)
         dwv_set_deadline();
   }
   return 0;
}

static void
darwin_submitqueue_close(struct tu_device *dev, struct tu_queue *queue)
{
}

/* ---- GPU address space: the client picks addresses out of [va_start, va_start + va_size). ---- */

static int
darwin_va_cmp_address(const struct rb_node *a, const struct rb_node *b)
{
   const struct darwin_va_hole *x = rb_node_data(struct darwin_va_hole, a, by_address);
   const struct darwin_va_hole *y = rb_node_data(struct darwin_va_hole, b, by_address);
   return x->start > y->start ? -1 : x->start < y->start ? 1 : 0;
}

static int
darwin_va_cmp_size(const struct rb_node *a, const struct rb_node *b)
{
   const struct darwin_va_hole *x = rb_node_data(struct darwin_va_hole, a, by_size);
   const struct darwin_va_hole *y = rb_node_data(struct darwin_va_hole, b, by_size);
   if (x->size != y->size)
      return x->size > y->size ? -1 : 1;
   return x->start > y->start ? -1 : x->start < y->start ? 1 : 0;
}

/* rb_tree_insert puts a node on the left when cmp(existing, new) < 0, so the comparators above answer the opposite of the natural order:
 * the left subtree holds the smaller keys, first/next walk upwards, and both lookups below descend by hand. */
static struct darwin_va_hole *
darwin_va_smallest_fit(struct darwin_va *va, uint64_t size)
{
   struct rb_node *best = NULL;
   for (struct rb_node *x = va->size.root; x;) {
      if (rb_node_data(struct darwin_va_hole, x, by_size)->size >= size) {
         best = x;
         x = x->left;
      } else {
         x = x->right;
      }
   }
   return best ? rb_node_data(struct darwin_va_hole, best, by_size) : NULL;
}

/* The hole with the largest start at or below the address. */
static struct darwin_va_hole *
darwin_va_hole_at_or_below(struct darwin_va *va, uint64_t address)
{
   struct rb_node *best = NULL;
   for (struct rb_node *x = va->address.root; x;) {
      if (rb_node_data(struct darwin_va_hole, x, by_address)->start <= address) {
         best = x;
         x = x->right;
      } else {
         x = x->left;
      }
   }
   return best ? rb_node_data(struct darwin_va_hole, best, by_address) : NULL;
}

static bool
darwin_va_add(struct darwin_va *va, uint64_t start, uint64_t size)
{
   if (!size)
      return true;
   struct darwin_va_hole *hole = (struct darwin_va_hole *)calloc(1, sizeof(*hole));
   if (!hole)
      return false;   /* the range is lost, not reused: never handed out twice */
   hole->start = start;
   hole->size = size;
   rb_tree_insert(&va->address, &hole->by_address, darwin_va_cmp_address);
   rb_tree_insert(&va->size, &hole->by_size, darwin_va_cmp_size);
   ++va->holes;
   return true;
}

static void
darwin_va_del(struct darwin_va *va, struct darwin_va_hole *hole)
{
   rb_tree_remove(&va->address, &hole->by_address);
   rb_tree_remove(&va->size, &hole->by_size);
   --va->holes;
   free(hole);
}

/* Called with dw_lifetime_lock held. The last reference owns every remaining
 * transport allocation, including any BO retained after a device loss. */
static void
dw_put_connection_locked(void)
{
   assert(dw_users);
   if (--dw_users)
      return;

   dw_close_connection();
   pthread_mutex_lock(&darwin_va_lock);
   while (struct rb_node *node = rb_tree_first(&dw_va.address))
      darwin_va_del(&dw_va, rb_node_data(struct darwin_va_hole, node, by_address));
   dw_va = {};
   pthread_mutex_unlock(&darwin_va_lock);
}

static void
dw_put_connection(void)
{
   pthread_mutex_lock(&dw_lifetime_lock);
   dw_put_connection_locked();
   pthread_mutex_unlock(&dw_lifetime_lock);
}

/* Takes [at, at + size) out of a hole that contains it; what is left on either side stays free. */
static void
darwin_va_carve(struct darwin_va *va, struct darwin_va_hole *hole, uint64_t at, uint64_t size)
{
   const uint64_t begin = hole->start, end = hole->start + hole->size;
   darwin_va_del(va, hole);
   darwin_va_add(va, begin, at - begin);
   darwin_va_add(va, at + size, end - (at + size));
   ++va->allocs;
   va->used += size;
}

/* From the smallest hole that fits (best fit); a high allocation takes the end of it. 0 when nothing fits. */
static uint64_t
darwin_va_alloc(struct darwin_va *va, uint64_t size, uint64_t alignment, bool high)
{
   if (!size || !alignment || (alignment & (alignment - 1)))
      return 0;
   struct darwin_va_hole *hole = darwin_va_smallest_fit(va, size);
   while (hole) {
      const uint64_t end = hole->start + hole->size;
      uint64_t at;
      bool fits;
      if (high) {
         at = (end - size) & ~(alignment - 1);
         fits = at >= hole->start;
      } else {
         at = (hole->start + alignment - 1) & ~(alignment - 1);
         fits = at >= hole->start && at <= end && end - at >= size;
      }
      if (fits) {
         darwin_va_carve(va, hole, at, size);
         return at;
      }
      struct rb_node *next = rb_node_next(&hole->by_size);
      hole = next ? rb_node_data(struct darwin_va_hole, next, by_size) : NULL;
   }
   return 0;
}

/* The range at a client-chosen address, when it is all free. */
static bool
darwin_va_alloc_at(struct darwin_va *va, uint64_t address, uint64_t size)
{
   struct darwin_va_hole *hole = darwin_va_hole_at_or_below(va, address);
   if (!size || !hole || address - hole->start >= hole->size || hole->start + hole->size - address < size)
      return false;
   darwin_va_carve(va, hole, address, size);
   return true;
}

/* Returns a range and merges it with the free holes that touch it. A range that overlaps a free hole is a double free: refused. */
static void
darwin_va_free(struct darwin_va *va, uint64_t address, uint64_t size)
{
   if (!size)
      return;
   struct darwin_va_hole *below = darwin_va_hole_at_or_below(va, address);
   struct rb_node *after = below ? rb_node_next(&below->by_address) : rb_tree_first(&va->address);
   struct darwin_va_hole *above = after ? rb_node_data(struct darwin_va_hole, after, by_address) : NULL;
   if ((below && below->start + below->size > address) || (above && above->start < address + size)) {
      mesa_loge("darwin: GPU range %#llx+%#llx freed over a free hole", (unsigned long long)address,
                (unsigned long long)size);
      return;
   }
   uint64_t begin = address, end = address + size;
   if (below && below->start + below->size == address) {
      begin = below->start;
      darwin_va_del(va, below);
      ++va->merges;
   }
   if (above && above->start == end) {
      end = above->start + above->size;
      darwin_va_del(va, above);
      ++va->merges;
   }
   darwin_va_add(va, begin, end - begin);
   ++va->frees;
   va->used -= size;
}

static VkResult
darwin_allocate_iova(uint64_t size, uint64_t client_iova,
                     enum tu_bo_alloc_flags flags, uint64_t *iova)
{
   struct darwin_va *va = &dw_va;
   *iova = 0;
   pthread_mutex_lock(&darwin_va_lock);
   if (!va->seeded) {
      va->seeded = true;
      darwin_va_add(va, dw.info.va_start, dw.info.va_size);
   }
   if (flags & TU_BO_ALLOC_REPLAYABLE) {
      if (client_iova) {
         if (darwin_va_alloc_at(va, client_iova, size))
            *iova = client_iova;
         else {
            pthread_mutex_unlock(&darwin_va_lock);
            return VK_ERROR_INVALID_OPAQUE_CAPTURE_ADDRESS;
         }
      } else {
         *iova = darwin_va_alloc(va, size, os_page_size, true);
      }
   } else {
      *iova = darwin_va_alloc(va, size, os_page_size, false);
   }
   /* An address range is what this device runs out of without the kernel refusing anything (the virtio GPU gives each context a
    * slice of the host GPU's address space, 2 GiB): say so, with what the range holds, so a lost device is traced to it. */
   const uint64_t used = va->used, holes = va->holes;
   pthread_mutex_unlock(&darwin_va_lock);
   if (!*iova)
      mesa_loge("darwin: no GPU address range of %llu bytes: %llu of %llu bytes in use, %llu holes", (unsigned long long)size,
                (unsigned long long)used, (unsigned long long)dw.info.va_size, (unsigned long long)holes);
   return *iova ? VK_SUCCESS : VK_ERROR_OUT_OF_DEVICE_MEMORY;
}

static void
darwin_trace_large_bo(const char *event, const struct darwin_retire_state *retire,
                     uint64_t handle, uint64_t size, uint64_t detail)
{
   if (size < (16ull << 20) || !dwv_uses_xnudrm())
      return;
   os_log_error(OS_LOG_DEFAULT,
                "YUDI_BO %{public}s device=%{public}p handle=%llu size=%llu detail=%llu",
                event, retire, (unsigned long long)handle, (unsigned long long)size,
                (unsigned long long)detail);
}

static void
darwin_free_iova(uint64_t iova, uint64_t size)
{
   pthread_mutex_lock(&darwin_va_lock);
   darwin_va_free(&dw_va, iova, size);
   pthread_mutex_unlock(&darwin_va_lock);
}

/* Hands the CPU lease, the kernel allocation and the GPU range of a BO back. VK_NOT_READY: the kernel still holds it (retry later);
 * anything else is final (an unexpected kernel status loses the device). Called under retire->lock. */
static VkResult
darwin_release_native(struct tu_device *dev, struct darwin_retire_state *retire, uint64_t handle, uint64_t iova,
                      uint64_t size, void **mapping, uint32_t *token)
{
   if (*token) {
      if (*mapping) {
         kern_return_t kr = IOConnectUnmapMemory64(dw.conn, *token, mach_task_self(), (mach_vm_address_t)(uintptr_t)*mapping);
         if (kr != KERN_SUCCESS)
            return retire->failure = vk_device_set_lost(&dev->vk, "deferred CPU unmap failed: 0x%x", kr);
         *mapping = NULL;
      }
      NativeAdrenoAbiBoCpuUnmap undo = {.handle = handle, .token = *token};
      kern_return_t kr = dw_call(NativeAdrenoMethodBoCpuUnmap, &undo, sizeof(undo), NULL, 0);
      if (kr != KERN_SUCCESS)
         return retire->failure = vk_device_set_lost(&dev->vk, "deferred CPU lease release failed: 0x%x", kr);
      *token = 0;
   }
   const bool owns_iova = !dwv_native_bo_enabled() || !dwv_bo_uses_native_va(handle);
   NativeAdrenoAbiBoFree release = {.handle = handle};
   kern_return_t kr = dw_call(NativeAdrenoMethodBoFree, &release, sizeof(release), NULL, 0);
   if (kr == kIOReturnBusy)
      return VK_NOT_READY;
   if (kr != KERN_SUCCESS)
      return retire->failure = vk_device_set_lost(&dev->vk, "deferred BoFree failed: 0x%x", kr);
   if (owns_iova)
      darwin_free_iova(iova, size);
   darwin_trace_large_bo("released", retire, handle, size, retire->cache_bytes);
   return VK_SUCCESS;
}

/* The size class of an allocation: a multiple of 4 KiB, then of a quarter of the power of two below it (at most 12.5 % over). */
static uint64_t
darwin_size_class(uint64_t size)
{
   size = (size + 4095) & ~(uint64_t)4095;
   if (size <= 16384)
      return size;
   const uint64_t step = ((uint64_t)1 << (63 - __builtin_clzll(size - 1))) / 4;
   return (size + step - 1) / step * step;
}

/* The linear 4K x420 import already has a guest-page-aligned size.
 * Keep that size rather than adding unused tail pages to every live frame. */
static constexpr uint64_t x420_backing_bytes = 27672576;
static constexpr uint64_t x420_previous_size_class = 28ull << 20;

static bool
darwin_is_window_server(void)
{
   static const bool window_server = [] {
      const char *name = getprogname();
      return name && !strcmp(name, "WindowServer");
   }();
   return window_server;
}

static uint64_t
darwin_backing_size(uint64_t size, bool &cacheable)
{
   if (!cacheable ||
       (size == x420_backing_bytes && dwv_uses_xnudrm() && darwin_is_window_server()))
      return size;

   const uint64_t rounded = darwin_size_class(size);
   /* XnuDrm already excludes ordinary BOs this large from the cache. Avoid
    * paying for the rounded tail. Keep both existing video classifications,
    * which still depend on the exact buffer length in the host allocator. */
   if (dwv_uses_xnudrm() && rounded >= (16ull << 20) &&
       size != x420_backing_bytes && size != x420_previous_size_class &&
       rounded != x420_previous_size_class &&
       debug_get_bool_option("TU_DARWIN_EXACT_UNCACHED", true)) {
      cacheable = false;
      return size;
   }

   return rounded;
}

/* BOs of at most 1 MiB are kept in a budget of their own (TU_DARWIN_BO_CACHE_SMALL_MB, 16 by default; 0: one budget for every BO,
 * as before), the others in darwin_cache_budget's. On the DroidVM board a new BO is a round trip through the host's one virtio-gpu
 * worker -- 10-35 ms for an 8 KiB one while a transition runs, about as long as for 64 MiB -- and in the render server the pooled
 * 64 MiB blocks it frees took most of the shared budget, so the small BOs of command streams and descriptors went almost as soon
 * as they were cached: 35 % of 20480 allocations reused, 11090 evictions, the misses' new BOs stalling Settings' opening, the app
 * switcher and Spotlight 100-270 ms each. */
static uint64_t
darwin_cache_small_budget(void)
{
   static uint64_t budget = UINT64_MAX;
   if (budget == UINT64_MAX) {
      const char *text = getenv("TU_DARWIN_BO_CACHE_SMALL_MB");
      budget = (text && *text ? strtoull(text, NULL, 10) : 16) << 20;
   }
   return budget;
}

static bool
darwin_small(uint64_t size)
{
   return size <= ((uint64_t)1 << 20) && darwin_cache_small_budget();
}

static void
darwin_cache_log(struct darwin_retire_state *retire)
{
   const struct darwin_bo_cache_stats *st = &retire->cache_stats;
   fprintf(stderr, "NativeAdreno BO cache: %llu allocations, %llu reused (%llu.%llu%%), %llu cached now (%llu MiB), %llu evicted, %llu flushed, %llu free GPU ranges\n",
           (unsigned long long)st->lookups, (unsigned long long)st->hits, (unsigned long long)(st->hits * 100 / st->lookups),
           (unsigned long long)(st->hits * 1000 / st->lookups % 10), (unsigned long long)retire->cache_count,
           (unsigned long long)(retire->cache_bytes >> 20), (unsigned long long)st->evictions, (unsigned long long)st->flushes,
           (unsigned long long)darwin_va_hole_count());
   fprintf(stderr, "NativeAdreno BO cache: of BOs up to 1 MiB %llu allocations, %llu reused, %llu KiB cached now, %llu evicted\n",
           (unsigned long long)st->small_lookups, (unsigned long long)st->small_hits, (unsigned long long)(retire->small_bytes >> 10),
           (unsigned long long)st->small_evictions);
}

/* Drops the cache entry at the index for real. VK_NOT_READY keeps it. */
static VkResult
darwin_cache_evict(struct tu_device *dev, struct darwin_retire_state *retire, unsigned at)
{
   struct darwin_cached_bo *e = &retire->cache[at];
   VkResult result = darwin_release_native(dev, retire, e->handle, e->iova, e->size, &e->mapping, &e->token);
   if (result != VK_SUCCESS)
      return result;
   retire->cache_bytes -= e->size;
   if (e->storage_class == darwin_cache_class::small)
      retire->small_bytes -= e->size;
   else if (e->storage_class == darwin_cache_class::video_shadow)
      retire->video_shadow_bytes -= e->size;
   *e = retire->cache[--retire->cache_count];
   ++retire->cache_stats.evictions;
   return VK_SUCCESS;
}

/* The most bytes the cache keeps (TU_DARWIN_BO_CACHE_MB, 96 by default; 0: no limit, as before): past it the least recently cached BOs
 * go as one is put. On a virtual GPU every cached BO is wired guest memory, and memory pressure alone never reached the cache there: the
 * iPadOS 27 render server's cache grew to 434 MiB over a minute of page swipes at 2048x2732 (BOs of every size a frame frees, the
 * classes rarely asked again) while the guest ran out of free pages with 1.4 GiB still counted available, below no pressure level. */
static uint64_t
darwin_cache_budget(void)
{
   static uint64_t budget = UINT64_MAX;
   if (budget == UINT64_MAX) {
      const char *text = getenv("TU_DARWIN_BO_CACHE_MB");
      const uint64_t mb = text && *text ? strtoull(text, NULL, 10) : 96;
      budget = mb ? mb << 20 : UINT64_MAX - 1;
   }
   return budget;
}

/* Called under retire->lock with a BO whose fence completed. True: the cache took it whole. */
static bool
darwin_cache_put(struct tu_device *dev, struct darwin_retire_state *retire, const struct darwin_retired_bo *bo)
{
   /* WindowServer rebuilds up to eight 28 MiB x420 shadow buffers while
    * locking this display. Reuse their fence-complete backing across that
    * transition. They remain eligible for the usual pressure flush. */
   const uint64_t shadow_budget = 8 * x420_previous_size_class;
   const bool xnudrm = dwv_uses_xnudrm();
   const bool video_shadow = xnudrm && darwin_is_window_server() &&
                             (bo->size == x420_backing_bytes ||
                              bo->size == x420_previous_size_class);
   if (video_shadow ? retire->video_shadow_bytes + bo->size > shadow_budget :
                      xnudrm && bo->size >= (16ull << 20))
      return false;
   const bool small = darwin_small(bo->size);
   const darwin_cache_class storage_class = video_shadow ? darwin_cache_class::video_shadow :
                                          small ? darwin_cache_class::small :
                                                  darwin_cache_class::ordinary;
   const uint64_t budget = video_shadow ? shadow_budget :
                           small ? darwin_cache_small_budget() : darwin_cache_budget();
   if (retire->cache_count == retire->cache_capacity) {
      const unsigned capacity = retire->cache_capacity ? retire->cache_capacity * 2 : 64;
      struct darwin_cached_bo *cache = (struct darwin_cached_bo *)realloc(retire->cache, capacity * sizeof(*cache));
      if (!cache)
         return false;   /* the BO is released instead */
      retire->cache = cache;
      retire->cache_capacity = capacity;
   }
   /* A BO larger than its budget is released instead: cached, it stayed as the one just put however far past the budget it held
    * the cache (DroidVM: a client's 16 MiB budget kept a freed 32 MiB block of the wallpaper's for good). */
   if (bo->size > budget)
      return false;
   retire->cache[retire->cache_count++] = {bo->handle, bo->iova, bo->size, ++retire->cache_stamp, bo->mapping, bo->token,
                                           bo->gpu_access, storage_class, os_time_get_nano()};
   retire->cache_bytes += bo->size;
   if (small)
      retire->small_bytes += bo->size;
   else if (video_shadow)
      retire->video_shadow_bytes += bo->size;
   if (retire->cache_bytes > retire->cache_stats.bytes_peak)
      retire->cache_stats.bytes_peak = retire->cache_bytes;
   ++retire->cache_stats.inserts;
   darwin_trace_large_bo("cached", retire, bo->handle, bo->size, retire->cache_bytes);
   /* Past its budget the least recently cached BOs of the same budget go, never the one just put. */
   if (video_shadow)
      return true;
   while ((small ? retire->small_bytes :
                   retire->cache_bytes - retire->small_bytes - retire->video_shadow_bytes) > budget) {
      int oldest = -1;
      for (unsigned i = 0; i < retire->cache_count; ++i) {
         const struct darwin_cached_bo *e = &retire->cache[i];
         if (e->stamp != retire->cache_stamp && e->storage_class == storage_class &&
             (oldest < 0 || e->stamp < retire->cache[oldest].stamp))
            oldest = (int)i;
      }
      if (oldest < 0 || darwin_cache_evict(dev, retire, (unsigned)oldest) != VK_SUCCESS)
         break;
      if (small)
         ++retire->cache_stats.small_evictions;
   }
   return true;
}

/* The most recently cached BO of a class (its pages are the warmest). A BO the caller needs zeroed must have a CPU view to zero it by. */
static bool
darwin_cache_get(struct darwin_retire_state *retire, uint64_t size,
                 tu_darwin_gpu_access gpu_access, bool need_mapping, struct darwin_cached_bo *out)
{
   ++retire->cache_stats.lookups;
   const bool small = darwin_small(size);
   if (small)
      ++retire->cache_stats.small_lookups;
   int best = -1;
   for (unsigned i = 0; i < retire->cache_count; ++i) {
      const struct darwin_cached_bo *e = &retire->cache[i];
      /* The class asked for, or a BO up to a quarter larger (the smallest such, then the most recent). */
      if (e->size >= size && e->size - size <= size / 4 &&
          e->gpu_access == gpu_access && (!need_mapping || e->mapping) &&
          (best < 0 || e->size < retire->cache[best].size ||
           (e->size == retire->cache[best].size && e->stamp > retire->cache[best].stamp)))
         best = (int)i;
   }
   if (best >= 0) {
      *out = retire->cache[best];
      retire->cache_bytes -= out->size;
      if (out->storage_class == darwin_cache_class::small)
         retire->small_bytes -= out->size;
      else if (out->storage_class == darwin_cache_class::video_shadow)
         retire->video_shadow_bytes -= out->size;
      retire->cache[best] = retire->cache[--retire->cache_count];
      ++retire->cache_stats.hits;
      darwin_trace_large_bo("reused", retire, out->handle, out->size, retire->cache_bytes);
      if (small)
         ++retire->cache_stats.small_hits;
   }
   if (!(retire->cache_stats.lookups & 4095))
      darwin_cache_log(retire);
   return best >= 0;
}

/* Memory ran out (kernel pool or GPU range): everything cached goes back. */
static bool
darwin_cache_flush(struct tu_device *dev, struct darwin_retire_state *retire)
{
   bool any = retire->cache_count != 0;
   for (unsigned i = retire->cache_count; i-- > 0;)
      darwin_cache_evict(dev, retire, i);
   if (any)
      ++retire->cache_stats.flushes;
   return any;
}

/* Called under retire->lock: once per memory-pressure notification the whole cache goes back. */
static void
darwin_cache_trim(struct tu_device *dev, struct darwin_retire_state *retire)
{
   const uint32_t pressure = p_atomic_read(&darwin_memory_pressure);
   if (pressure == retire->pressure_seen)
      return;
   retire->pressure_seen = pressure;
   darwin_cache_flush(dev, retire);
}

/* The process's memory-pressure source, made once: libdispatch delivers the kernel's memorystatus levels to it. */
static void
darwin_watch_memory_pressure(void)
{
   static pthread_once_t once = PTHREAD_ONCE_INIT;
   pthread_once(&once, [] {
      /* Also the process's own limit (libdispatch's DISPATCH_MEMORYPRESSURE_PROC_LIMIT_WARN 0x10 and _CRITICAL 0x20, source_private.h):
       * jetsam ends a process at its footprint limit with no system-wide level reached, and a cached BO's CPU view counts in that
       * footprint (as IOKit-mapped memory) -- a widget extension or a daemon with a limit of tens of MiB. */
      const unsigned long proc_limit = 0x10 | 0x20;
      dispatch_source_t source = dispatch_source_create(DISPATCH_SOURCE_TYPE_MEMORYPRESSURE, 0,
                                                        DISPATCH_MEMORYPRESSURE_WARN | DISPATCH_MEMORYPRESSURE_CRITICAL | proc_limit,
                                                        dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
      if (!source)
         source = dispatch_source_create(DISPATCH_SOURCE_TYPE_MEMORYPRESSURE, 0,
                                         DISPATCH_MEMORYPRESSURE_WARN | DISPATCH_MEMORYPRESSURE_CRITICAL,
                                         dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
      if (!source)
         return;
      dispatch_source_set_event_handler_f(source, [](void *) { p_atomic_inc(&darwin_memory_pressure); });
      dispatch_activate(source);
   });
}

static void
darwin_observe_bomap_retirement(struct darwin_bomap_witness *witness,
                                const struct darwin_retired_bo *bo, bool ready, bool deferred)
{
   if (!ready) {
      ++witness->fence_pending;
      witness->fence_pending_bytes += bo->size;
      return;
   }
   ++witness->ready;
   witness->ready_bytes += bo->size;
   if (!witness->cacheable || !bo->cacheable || bo->size != witness->backing ||
       bo->gpu_access != witness->gpu_access || (witness->need_mapping && !bo->mapping))
      return;

   ++witness->exact_ready;
   witness->exact_deferred += deferred;
   witness->exact_mapped += bo->mapping && bo->token;
}

/* Called under retire->lock. All fence polls are nonblocking. Failed/uncertain
 * releases retain the record and the IOVA; a busy BO is retried by a later sweep. */
static VkResult
darwin_reap_locked(struct tu_device *dev, struct darwin_retire_state *retire,
                   unsigned *pressure_release_budget = nullptr,
                   struct darwin_bomap_witness *witness = nullptr)
{
   if (retire->failure != VK_SUCCESS)
      return retire->failure;
   if (pressure_release_budget && !*pressure_release_budget)
      return VK_SUCCESS;
   const uint64_t paused_until = retire->pressure_wake ?
      darwin_pressure_until_ns.load(std::memory_order_acquire) : 0;
   const bool paused = paused_until && uint64_t(os_time_get_nano()) < paused_until;
   /* Keep observations within this sweep. Some transports return wrapping
    * hardware timestamps and a previously pending fence can now be done. */
   uint64_t completed_fence = 0, pending_fence = 0;
   bool have_completed_fence = false, have_pending_fence = false;
   /* Every entry is looked at, not only the oldest: one BO behind a fence still in flight must not hold back the completed ones queued
    * after it (they would miss the cache). Entries that are not done yet keep their order at the front of the ring. */
   const unsigned total = retire->count;
   if (witness) {
      witness->queued = total;
      witness->pressure_paused = paused;
   }
   /* The worker rotates through bounded windows to keep host fence polls off
    * the hot path while still reaching later records behind pending fences.
    * Keep the next cursor in the compacted ring, including after a foreground
    * sweep removes entries before it. */
   const unsigned start = MIN2(retire->pressure_scan_cursor, total);
   const unsigned finish = start + MIN2(total - start, darwin_pressure_inspect_limit);
   const unsigned old_cursor = pressure_release_budget ? finish : start;
   unsigned kept = 0, next_cursor = 0;
   for (unsigned i = 0; i < total; ++i) {
      if (i == old_cursor)
         next_cursor = kept;
      struct darwin_retired_bo *bo = &retire->entries[(retire->head + i) % retire->capacity];
      bool ready = retire->failure == VK_SUCCESS &&
                   (!pressure_release_budget || (i >= start && i < finish && *pressure_release_budget));
      if (ready && bo->fence) {
         if (have_pending_fence && bo->fence == pending_fence) {
            ready = false;
         } else if (!have_completed_fence || bo->fence != completed_fence) {
            VkResult result = dw_wait_fence_raw(dev, bo->fence, 0);
            if (result == VK_TIMEOUT) {
               ready = false;
               have_pending_fence = true;
               pending_fence = bo->fence;
            } else if (result != VK_SUCCESS) {
               retire->failure = result;
               ready = false;
            } else {
               have_completed_fence = true;
               completed_fence = bo->fence;
            }
         }
      }
      /* While the worker is handling pressure, return every fence-complete
       * BO directly. Imports and uncached large BOs also hold host pages. */
      const bool defer_cache = paused && bo->cacheable && !pressure_release_budget;
      if (witness && retire->failure == VK_SUCCESS)
         darwin_observe_bomap_retirement(witness, bo, ready, defer_cache);
      if (ready && defer_cache)
         ready = false;
      if (ready && (pressure_release_budget || !bo->cacheable || !darwin_cache_put(dev, retire, bo))) {
         if (pressure_release_budget)
            --*pressure_release_budget;
         VkResult released = darwin_release_native(dev, retire, bo->handle, bo->iova, bo->size, &bo->mapping, &bo->token);
         if (released == VK_NOT_READY) {
            ready = false;
         } else if (released != VK_SUCCESS) {
            retire->failure = released;
            ready = false;
         } else if (pressure_release_budget) {
            ++retire->pressure_reaped;
            retire->pressure_reaped_bytes += bo->size;
         }
      }
      if (ready) {
         ++retire->reaped;
      } else {
         retire->entries[(retire->head + kept) % retire->capacity] = *bo;
         ++kept;
      }
   }
   for (unsigned i = kept; i < total; ++i)
      retire->entries[(retire->head + i) % retire->capacity] = {};
   retire->count = kept;
   retire->pressure_scan_cursor = next_cursor < kept ? next_cursor : 0;
   return retire->failure;
}

/* Adapted from the idle trim in UniXNU-piano (MIT). XnuDrm creates the
 * backing at BoMap, so this first step runs retirement and expiry without
 * extending BoMap's synchronous retry. Every cached BO has the same idle lifetime. */
static constexpr uint64_t darwin_idle_age_ns = 2000000000ull;

static void
darwin_arm_idle_trim(struct darwin_retire_state *retire)
{
   if (!retire->trim_timer || retire->trim_stopping || retire->failure != VK_SUCCESS)
      return;

   const uint64_t now = os_time_get_nano();
   if (!retire->idle_trim_ns && (retire->count || retire->cache_count))
      retire->idle_trim_ns = now + darwin_idle_age_ns;
   if (!retire->pressure_trim_ns && retire->pressure_wake && retire->count) {
      /* A BO can enter retirement after an empty pressure sweep stopped
       * polling. Follow its fence even if the foreground poll timed out. */
      const uint64_t until = darwin_pressure_until_ns.load(std::memory_order_acquire);
      if (now < until && until - now > darwin_pressure_batch_ns)
         retire->pressure_trim_ns = now + darwin_pressure_batch_ns;
   }

   const bool pressure_first = retire->pressure_trim_ns &&
      (!retire->idle_trim_ns || retire->pressure_trim_ns <= retire->idle_trim_ns);
   const uint64_t due = pressure_first ? retire->pressure_trim_ns : retire->idle_trim_ns;
   if (!due || due == retire->trim_due_ns)
      return;

   retire->trim_due_ns = due;
   dispatch_source_set_timer(retire->trim_timer,
                             dispatch_time(DISPATCH_TIME_NOW, due > now ? due - now : 0),
                             DISPATCH_TIME_FOREVER, pressure_first ? 1000000ull : darwin_idle_age_ns / 4);
}

static void
darwin_schedule_host_trim(struct darwin_retire_state *retire, uint32_t epoch, bool relayed)
{
   pthread_mutex_lock(&retire->lock);
   if (!retire->trim_stopping &&
       darwin_newer_pressure_epoch(epoch, p_atomic_read_relaxed(&retire->host_epoch_seen))) {
      p_atomic_set(&retire->host_epoch_seen, epoch);
      const uint64_t now = os_time_get_nano();
      if (now < darwin_pressure_until_ns.load(std::memory_order_acquire)) {
         retire->pressure_relayed = relayed;
         retire->pressure_trim_ns = now;
         darwin_arm_idle_trim(retire);
      }
   }
   pthread_mutex_unlock(&retire->lock);
}

static void
darwin_local_pressure_wake(void *context)
{
   darwin_schedule_host_trim(static_cast<struct darwin_retire_state *>(context),
                             darwin_host_epoch.load(std::memory_order_acquire), false);
}

/* Cache entries already passed their fence. Take the oldest cold entries
 * first, including idle x420 shadows. Busy entries can be retried next pass. */
static void
darwin_reclaim_cold_cache(struct tu_device *dev, struct darwin_retire_state *retire,
                          uint64_t now, unsigned *budget)
{
   uint64_t stamp = 0;
   while (*budget) {
      int oldest = -1;
      for (unsigned i = 0; i < retire->cache_count; ++i) {
         const auto &entry = retire->cache[i];
         if (entry.stamp > stamp && now >= entry.cached_ns + darwin_pressure_cold_ns &&
             (oldest < 0 || entry.stamp < retire->cache[oldest].stamp))
            oldest = i;
      }
      if (oldest < 0)
         return;
      const auto entry = retire->cache[oldest];
      stamp = entry.stamp;
      --*budget;
      const VkResult result = darwin_cache_evict(dev, retire, oldest);
      if (result == VK_SUCCESS) {
         ++retire->pressure_evicted;
         retire->pressure_evicted_bytes += entry.size;
      } else if (result != VK_NOT_READY) {
         return;
      }
   }
}

static void
darwin_pressure_trim(struct tu_device *dev, struct darwin_retire_state *retire, uint64_t now)
{
   const uint64_t until = darwin_pressure_until_ns.load(std::memory_order_acquire);
   if (now >= until)
      return;

   const uint64_t before_cache = retire->pressure_evicted_bytes;
   const uint64_t before_reap = retire->pressure_reaped_bytes;
   unsigned budget = darwin_pressure_release_limit;
   darwin_reclaim_cold_cache(dev, retire, now, &budget);
   if (darwin_reap_locked(dev, retire, &budget) != VK_SUCCESS)
      return;

   if (now >= retire->pressure_report_ns &&
       (before_cache != retire->pressure_evicted_bytes || before_reap != retire->pressure_reaped_bytes)) {
      retire->pressure_report_ns = now + darwin_pressure_cold_ns;
      os_log(OS_LOG_DEFAULT,
             "YUDI_PRESSURE_TRIM epoch=%u source=%{public}s cached=%llu cache_bytes=%llu retired=%llu retire_bytes=%llu pending=%u",
             p_atomic_read_relaxed(&retire->host_epoch_seen), retire->pressure_relayed ? "relay" : "local",
             (unsigned long long)retire->pressure_evicted, (unsigned long long)retire->pressure_evicted_bytes,
             (unsigned long long)retire->pressure_reaped, (unsigned long long)retire->pressure_reaped_bytes,
             retire->count);
   }

   /* A fence that was still pending may retire without another host epoch
    * or another application call. Revisit only during the pressure window. */
   uint64_t next = retire->count ? now + darwin_pressure_batch_ns : until;
   for (unsigned i = 0; i < retire->cache_count; ++i) {
      const uint64_t eligible = retire->cache[i].cached_ns + darwin_pressure_cold_ns;
      const uint64_t earliest = MAX2(eligible, now + darwin_pressure_batch_ns);
      next = MIN2(next, earliest);
   }
   if (next < until)
      retire->pressure_trim_ns = next;
}

static void
darwin_expire_idle_cache(struct tu_device *dev, struct darwin_retire_state *retire,
                         uint64_t now)
{
   for (unsigned i = retire->cache_count; i-- > 0;) {
      const auto &entry = retire->cache[i];
      if (now < entry.cached_ns || now - entry.cached_ns < darwin_idle_age_ns)
         continue;

      VkResult result = darwin_cache_evict(dev, retire, i);
      if (result == VK_SUCCESS)
         ++retire->idle_evicted;
      else if (result != VK_NOT_READY)
         break;
   }
}

static void
darwin_idle_trim_fire(void *context)
{
   auto *retire = static_cast<struct darwin_retire_state *>(context);
   pthread_mutex_lock(&retire->lock);
   retire->trim_due_ns = 0;
   if (!retire->trim_stopping) {
      auto *dev = retire->trim_device;
      const uint64_t now = os_time_get_nano();
      if (retire->pressure_trim_ns && retire->pressure_trim_ns <= now) {
         retire->pressure_trim_ns = 0;
         darwin_pressure_trim(dev, retire, now);
      }
      if (retire->idle_trim_ns && retire->idle_trim_ns <= now) {
         retire->idle_trim_ns = 0;
         const uint64_t before = retire->reaped;
         if (darwin_reap_locked(dev, retire) == VK_SUCCESS) {
            darwin_cache_trim(dev, retire);
            if (retire->failure == VK_SUCCESS)
               darwin_expire_idle_cache(dev, retire, now);
         }
         retire->idle_reaped += retire->reaped - before;
      }
      darwin_arm_idle_trim(retire);
   }
   pthread_mutex_unlock(&retire->lock);
}

static void
darwin_start_idle_trim(struct tu_device *dev, struct darwin_retire_state *retire)
{
   if (!dwv_uses_xnudrm() || !debug_get_bool_option("TU_DARWIN_IDLE_TRIM", true))
      return;

   retire->trim_queue = dispatch_queue_create("org.xnulinux.turnip.idle-trim", DISPATCH_QUEUE_SERIAL);
   if (!retire->trim_queue)
      return;

   retire->trim_timer = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, retire->trim_queue);
   if (!retire->trim_timer) {
      dispatch_release(retire->trim_queue);
      retire->trim_queue = nullptr;
      return;
   }

   retire->trim_device = dev;
   dispatch_set_context(retire->trim_timer, retire);
   dispatch_source_set_event_handler_f(retire->trim_timer, darwin_idle_trim_fire);
   dispatch_source_set_timer(retire->trim_timer, DISPATCH_TIME_FOREVER, DISPATCH_TIME_FOREVER, 0);
   dispatch_activate(retire->trim_timer);

   retire->pressure_token = -1;
   retire->pressure_wake = dispatch_source_create(DISPATCH_SOURCE_TYPE_DATA_ADD, 0, 0,
                                                  retire->trim_queue);
   if (!retire->pressure_wake)
      return;
   dispatch_set_context(retire->pressure_wake, retire);
   dispatch_source_set_event_handler_f(retire->pressure_wake, darwin_local_pressure_wake);
   dispatch_activate(retire->pressure_wake);

   static pthread_once_t relay_setup = PTHREAD_ONCE_INIT;
   pthread_once(&relay_setup, darwin_start_pressure_relay);
   int token;
   if (notify_register_dispatch(darwin_pressure_notification, &token, retire->trim_queue, ^(int received) {
      uint64_t epoch = 0;
      if (notify_get_state(received, &epoch) == NOTIFY_STATUS_OK && epoch <= 0x7fffffffu) {
         darwin_record_host_pressure(uint32_t(epoch));
         darwin_schedule_host_trim(retire, uint32_t(epoch), true);
      }
   }) == NOTIFY_STATUS_OK)
      retire->pressure_token = token;
}

static void
darwin_stop_idle_trim(struct darwin_retire_state *retire)
{
   if (!retire->trim_timer)
      return;

   pthread_mutex_lock(&retire->lock);
   retire->trim_stopping = true;
   pthread_mutex_unlock(&retire->lock);
   if (retire->pressure_token >= 0)
      notify_cancel(retire->pressure_token);
   if (retire->pressure_wake)
      dispatch_source_cancel(retire->pressure_wake);
   dispatch_source_cancel(retire->trim_timer);
   /* Drain callbacks before releasing BOs, the connection, or device state. */
   dispatch_sync_f(retire->trim_queue, nullptr, [](void *) {});
   if (retire->pressure_wake) {
      dispatch_release(retire->pressure_wake);
      retire->pressure_wake = nullptr;
   }
   dispatch_release(retire->trim_timer);
   dispatch_release(retire->trim_queue);
   retire->trim_timer = nullptr;
   retire->trim_queue = nullptr;
}

static VkResult
darwin_collect_retired(struct tu_device *dev, struct darwin_bomap_witness *witness)
{
   struct darwin_retire_state *retire = (struct darwin_retire_state *)dev->darwin_retire;
   pthread_mutex_lock(&retire->lock);
   if (witness && retire->bomap_witness_no_match && retire->bomap_witness_match)
      witness = nullptr;
   VkResult result = darwin_reap_locked(dev, retire, nullptr, witness);
   if (result == VK_SUCCESS) {
      darwin_cache_trim(dev, retire);
      if (witness && retire->failure == VK_SUCCESS) {
         witness->pending_after = retire->count;
         witness->cache_after = retire->cache_count;
         witness->captured = true;
      }
   }
   darwin_arm_idle_trim(retire);
   pthread_mutex_unlock(&retire->lock);
   return result;
}

static VkResult
darwin_map_failure(struct tu_device *dev, uint64_t handle, uint64_t iova,
                   uint64_t size, kern_return_t map_error, bool owns_iova = true)
{
   NativeAdrenoAbiBoFree release = {.handle = handle};
   kern_return_t cleanup = dw_call(NativeAdrenoMethodBoFree, &release, sizeof(release), NULL, 0);
   if (cleanup == KERN_SUCCESS) {
      if (owns_iova)   /* a lazy BO's address is its VMA's (darwin_sparse_vma_finish frees it) */
         darwin_free_iova(iova, size);
      return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoMap failed: 0x%x", map_error);
   }
   /* A failed map may have modified tables. Unknown cleanup never authorizes
    * reusing its IOVA, even though no tu_bo could be published to the caller. */
   struct darwin_retire_state *retire = (struct darwin_retire_state *)dev->darwin_retire;
   pthread_mutex_lock(&retire->lock);
   retire->failure = vk_device_set_lost(&dev->vk, "BoMap cleanup failed: 0x%x; retaining native allocation and IOVA", cleanup);
   VkResult result = retire->failure;
   pthread_mutex_unlock(&retire->lock);
   return result;
}

static void
darwin_trace_bomap(const char *event, const struct darwin_retire_state *retire,
                   uint64_t size, uint32_t status, unsigned cached = 0,
                   unsigned evicted = 0, uint64_t reclaimed = 0)
{
   os_log_error(OS_LOG_DEFAULT,
                "YUDI_BOMAP %{public}s device=%{public}p size=%llu status=0x%x cached=%u evicted=%u reclaimed=%llu",
                event, retire, (unsigned long long)size, status, cached, evicted,
                (unsigned long long)reclaimed);
}

static void
darwin_report_bomap_witness(struct darwin_retire_state *retire,
                            const struct darwin_bomap_witness &witness,
                            uint64_t requested, VkMemoryPropertyFlags mem_property,
                            enum tu_bo_alloc_flags flags, uint32_t epoch)
{
   pthread_mutex_lock(&retire->lock);
   bool &reported = witness.exact_deferred ? retire->bomap_witness_match :
                                             retire->bomap_witness_no_match;
   const bool keep = !reported;
   reported = true;
   pthread_mutex_unlock(&retire->lock);
   if (!keep)
      return;

   os_log_error(OS_LOG_DEFAULT,
      "YUDI_BOMAP witness-v1 device=%{public}p requested=%llu backing=%llu mem_property=0x%x bo_flags=0x%x "
      "epoch=%u age_us=%llu paused=%u queued=%u ready=%u ready_bytes=%llu fence_pending=%u "
      "fence_pending_bytes=%llu exact_ready=%u exact_deferred=%u exact_with_lease=%u "
      "pending_after=%u cache_after=%u",
      retire, (unsigned long long)requested, (unsigned long long)witness.backing,
      unsigned(mem_property), unsigned(flags), epoch,
      (unsigned long long)((os_time_get_nano() - witness.start_ns) / 1000),
      unsigned(witness.pressure_paused), witness.queued, witness.ready,
      (unsigned long long)witness.ready_bytes, witness.fence_pending,
      (unsigned long long)witness.fence_pending_bytes, witness.exact_ready,
      witness.exact_deferred, witness.exact_mapped, witness.pending_after, witness.cache_after);
}

/* After BoMap's round trip, a finished buffer may still be in retirement.
 * Reuse the bounded, nonblocking pressure sweep when the cache released
 * less backing than this allocation requested. */
static VkResult
darwin_reclaim_failed_bomap(struct tu_device *dev, struct darwin_retire_state *retire,
                            uint64_t size, kern_return_t status, uint32_t pressure_epoch,
                            bool *retry)
{
   pthread_mutex_lock(&retire->lock);
   const unsigned cached_before = retire->cache_count;
   const uint64_t cache_bytes_before = retire->cache_bytes;
   darwin_cache_flush(dev, retire);
   const unsigned evicted = cached_before - retire->cache_count;
   uint64_t reclaimed = cache_bytes_before - retire->cache_bytes;
   VkResult result = retire->failure;
   const bool cache_shortfall = reclaimed < size;
   const bool sweep_retired = result == VK_SUCCESS && retire->count &&
                              cache_shortfall;
   bool released_retired = false;
   if (sweep_retired) {
      const uint64_t before = retire->pressure_reaped;
      const uint64_t bytes_before = retire->pressure_reaped_bytes;
      unsigned budget = darwin_pressure_release_limit;
      result = darwin_reap_locked(dev, retire, &budget);
      released_retired = retire->pressure_reaped != before;
      reclaimed += retire->pressure_reaped_bytes - bytes_before;
      darwin_arm_idle_trim(retire);
   }
   const bool wait_retired = sweep_retired && result == VK_SUCCESS &&
                             !evicted && !released_retired;
   uint64_t observed_cache_bytes = retire->cache_bytes;
   uint64_t observed_retired_bytes = retire->pressure_reaped_bytes;
   pthread_mutex_unlock(&retire->lock);

   /* Preserve the installed bounded wait: sleeping must not hold the retire
    * lock, and a fence or Busy release remains owned until a later sweep.
    * This is a sleep-count bound, not a wall-clock deadline.
    */
   for (unsigned poll = 0; wait_retired && poll < 8 &&
                           result == VK_SUCCESS && !released_retired; ++poll) {
      usleep(25000);
      pthread_mutex_lock(&retire->lock);
      ++retire->pressure_waits;
      const uint64_t cache_released = observed_cache_bytes > retire->cache_bytes ?
         observed_cache_bytes - retire->cache_bytes : 0;
      const uint64_t retired_released = retire->pressure_reaped_bytes - observed_retired_bytes;
      reclaimed += cache_released + retired_released;
      released_retired = cache_released || retired_released;
      /* A concurrent release does not make a persistent device failure safe. */
      result = retire->failure;
      if (result == VK_SUCCESS && !released_retired && retire->count) {
         const uint64_t before = retire->pressure_reaped;
         const uint64_t bytes_before = retire->pressure_reaped_bytes;
         unsigned budget = darwin_pressure_release_limit;
         result = darwin_reap_locked(dev, retire, &budget);
         released_retired = retire->pressure_reaped != before;
         reclaimed += retire->pressure_reaped_bytes - bytes_before;
         darwin_arm_idle_trim(retire);
      }
      const bool pending = retire->count != 0;
      observed_cache_bytes = retire->cache_bytes;
      observed_retired_bytes = retire->pressure_reaped_bytes;
      pthread_mutex_unlock(&retire->lock);
      if (!pending)
         break;
   }

   /* Publish pressure after measuring releases made for this request. */
   darwin_observe_host_pressure(retire, pressure_epoch);
   *retry = result == VK_SUCCESS && (evicted || released_retired);
   const char *event = "no-cache-evicted";
   if (result != VK_SUCCESS)
      event = sweep_retired ? "retired-release-failed" : "cache-release-failed";
   else if (evicted && released_retired)
      event = "retry-after-eviction-and-retired-release";
   else if (evicted)
      event = "retry-after-eviction";
   else if (released_retired)
      event = "retry-after-retired-release";
   darwin_trace_bomap(event, retire, size, result == VK_SUCCESS ? status : uint32_t(result),
                      cached_before, evicted, reclaimed);
   return result;
}

/* ---- buffer objects ---- */

static void
darwin_report_grow_access(const struct tu_bo *bo, bool protected_bo)
{
   static std::atomic<unsigned> reported{0};
   const unsigned bit = protected_bo ? 2 : 1;
   if (reported.load(std::memory_order_relaxed) & bit ||
       reported.fetch_or(bit, std::memory_order_relaxed) & bit)
      return;
   os_log(OS_LOG_DEFAULT,
                "YUDI_DARWIN_CS_ACCESS role=grow protected=%u iova=0x%llx handle=0x%llx bytes=%llu",
                unsigned(protected_bo), (unsigned long long)bo->iova,
                (unsigned long long)bo->darwin_handle, (unsigned long long)bo->size);
}

static VkResult
darwin_bo_init(struct tu_device *dev, struct vk_object_base *base,
               struct tu_bo **out_bo, uint64_t size, uint64_t client_iova,
               VkMemoryPropertyFlags mem_property,
               enum tu_bo_alloc_flags flags, struct tu_sparse_vma *lazy_vma,
               const char *name)
{
   MESA_TRACE_FUNC();
   /* A lazily allocated memory's BO (tu_allocate_lazy_memory, the first pass that needs its memory) is made at its VMA's address,
    * which the VMA keeps, and is never cached: it goes with the memory, as it came. */
   const uint64_t requested_size = size;
   struct darwin_retire_state *retire = (struct darwin_retire_state *)dev->darwin_retire;
   /* TU_DARWIN_BO_CACHE=0 turns the cache off (the host checks of the release paths need every free to reach the kernel). */
   static const bool cache_enabled = debug_get_bool_option("TU_DARWIN_BO_CACHE", true);
   bool cacheable = cache_enabled && !(flags & TU_BO_ALLOC_REPLAYABLE) && !lazy_vma;
   const bool read_only = !!(flags & TU_BO_ALLOC_GPU_READ_ONLY);
   if (dwv_uses_xnudrm())
      size = ALIGN_POT(size, os_page_size);
   const bool native_va = dwv_native_bo_enabled() && !client_iova && !lazy_vma &&
                          !(flags & (TU_BO_ALLOC_REPLAYABLE | TU_BO_ALLOC_DMABUF));
   const bool grow_commands = flags & TU_BO_ALLOC_GROW_COMMANDS;
   const bool pipeline_bo =
      (flags & TU_BO_ALLOC_INTERNAL_RESOURCE) && name && name == dev->pipeline_suballoc.name;
   const bool empty_tes = flags & TU_BO_ALLOC_EMPTY_TES_STATE;
   const bool pipeline_commands = flags & TU_BO_ALLOC_PIPELINE_COMMANDS;
   const bool can_publish = native_va && read_only && tu_darwin_private_commands_enabled();
   if ((empty_tes || pipeline_commands) && !can_publish)
      return vk_error(dev, VK_ERROR_FEATURE_NOT_PRESENT);

   const bool protect_native_bo = native_va && read_only &&
                                  (grow_commands || pipeline_bo || empty_tes || pipeline_commands) &&
                                  dwv_native_bo_gpu_read_only_enabled();
   const auto gpu_access = empty_tes ? tu_darwin_gpu_access::private_empty_tes :
                           pipeline_commands ? tu_darwin_gpu_access::private_pipeline :
                           grow_commands && can_publish ? tu_darwin_gpu_access::private_grow :
                           pipeline_bo && can_publish ? tu_darwin_gpu_access::shared_pipeline :
                           protect_native_bo ? tu_darwin_gpu_access::enforced_read_only :
                           read_only ? tu_darwin_gpu_access::nominal_read_only :
                                       tu_darwin_gpu_access::writable;
   /* The pipeline allocator keeps its own reuse. GROW keeps its size
    * classes and whole-BO reuse. The dedicated empty state is device-owned. */
   cacheable &= !(protect_native_bo && (pipeline_bo || empty_tes));
   uint64_t alloc_size = darwin_backing_size(size, cacheable);
   static const bool want_bomap_witness =
      debug_get_bool_option("TU_DARWIN_BO_FAULT_WITNESS", false);
   struct darwin_bomap_witness witness = {};
   const bool trace_bomap = want_bomap_witness && dwv_uses_xnudrm() &&
      alloc_size >= (1ull << 20) && alloc_size <= (8ull << 20);
   if (trace_bomap) {
      witness.start_ns = os_time_get_nano();
      witness.backing = alloc_size;
      witness.gpu_access = gpu_access;
      witness.need_mapping = !!(flags & TU_BO_ALLOC_INTERNAL_RESOURCE);
      witness.cacheable = cacheable;
   }
   VkResult collected = darwin_collect_retired(dev, trace_bomap ? &witness : nullptr);
   if (collected != VK_SUCCESS)
      return collected;

   uint64_t iova = 0, handle = 0;
   void *cached_mapping = NULL;
   uint32_t cached_token = 0;
   bool reused = false;
   if (cacheable) {
      struct darwin_cached_bo hit;
      pthread_mutex_lock(&retire->lock);
      /* A concurrent release may have failed after the initial sweep.
       * Its cache entry can still exist even when its CPU mapping is gone. */
      const VkResult cache_status = retire->failure;
      if (cache_status == VK_SUCCESS)
         reused = darwin_cache_get(retire, alloc_size, gpu_access,
                                   !!(flags & TU_BO_ALLOC_INTERNAL_RESOURCE), &hit);
      pthread_mutex_unlock(&retire->lock);
      if (cache_status != VK_SUCCESS)
         return cache_status;
      if (reused) {
         handle = hit.handle;
         alloc_size = hit.size;
         iova = hit.iova;
         cached_mapping = hit.mapping;
         cached_token = hit.token;
         /* Device-internal BOs may rely on the zeroes a new BO has; application memory may not. */
         if ((flags & TU_BO_ALLOC_INTERNAL_RESOURCE) && cached_mapping)
            memset(cached_mapping, 0, size);
      }
   }

   bool retrying_bomap = false;
   for (bool flushed = false; !reused;) {
      VkResult result = VK_SUCCESS;
      if (lazy_vma)
         iova = lazy_vma->msm.iova;
      else if (!native_va)
         result = darwin_allocate_iova(alloc_size, client_iova, flags, &iova);
      if (result == VK_ERROR_OUT_OF_DEVICE_MEMORY && !flushed) {
         flushed = true;
         pthread_mutex_lock(&retire->lock);
         bool any = darwin_cache_flush(dev, retire);
         pthread_mutex_unlock(&retire->lock);
         if (any)
            continue;
      }
      if (result != VK_SUCCESS) {
         if (retrying_bomap)
            darwin_trace_bomap("retry-iova-failed", retire, alloc_size, result);
         return result;
      }

      NativeAdrenoAbiBoAlloc alloc = {.bytes = alloc_size, .align_log2 = 12, .contiguous = 0};
      NativeAdrenoAbiBoAllocReply reply = {};
      kern_return_t kr = dw_call(NativeAdrenoMethodBoAlloc, &alloc, sizeof(alloc), &reply, sizeof(reply));
      if (kr != KERN_SUCCESS) {
         if (!lazy_vma && !native_va)
            darwin_free_iova(iova, alloc_size);
         if (!flushed) {   /* the kernel pool may be held by cached BOs */
            flushed = true;
            pthread_mutex_lock(&retire->lock);
            bool any = darwin_cache_flush(dev, retire);
            pthread_mutex_unlock(&retire->lock);
            if (any)
               continue;
         }
         if (retrying_bomap)
            darwin_trace_bomap("retry-alloc-failed", retire, alloc_size, kr);
         return vk_errorf(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY, "BoAlloc failed: 0x%x", kr);
      }

      NativeAdrenoAbiBoMap map = {
         .handle = reply.handle,
         .iova = iova,
         .permissions = read_only ? 1u : 3u,
         .writeback = 0,
         .shareability = 2,
      };
      NativeAdrenoAbiBoMapReply mapped = {};
      uint32_t pressure_epoch = 0;
      dwv_bo_access wire_access = dwv_bo_access::ordinary;
      if (darwin_private_command_access(gpu_access))
         wire_access = dwv_bo_access::private_commands;
      else if (protect_native_bo)
         wire_access = dwv_bo_access::native_read_only;
      const dwv_pressure_observer pressure_observer = {darwin_observe_host_pressure, retire};
      kr = dw_call(NativeAdrenoMethodBoMap, &map, sizeof(map), &mapped, sizeof(mapped),
                   &pressure_epoch, wire_access, &pressure_observer);
      if (kr == KERN_SUCCESS)
         darwin_observe_host_pressure(retire, pressure_epoch);
      if (kr != KERN_SUCCESS) {
         if (!retrying_bomap && kr == kIOReturnNoMemory && witness.captured)
            darwin_report_bomap_witness(retire, witness, requested_size, mem_property, flags, pressure_epoch);
         VkResult result = darwin_map_failure(dev, reply.handle, iova, alloc_size, kr, !lazy_vma && !native_va);
         /* XnuDrm allocates the backing at BoMap. Retry once only after
          * cleaning up its failed handle and releasing other BOs. */
         if (!dwv_uses_xnudrm())
            return result;
         if (retrying_bomap) {
            darwin_observe_host_pressure(retire, pressure_epoch);
            darwin_trace_bomap("retry-map-failed", retire, alloc_size, kr);
            return result;
         }
         if (kr != kIOReturnNoMemory)
            return result;
         if (result != VK_ERROR_OUT_OF_DEVICE_MEMORY || flushed) {
            darwin_observe_host_pressure(retire, pressure_epoch);
            darwin_trace_bomap(result != VK_ERROR_OUT_OF_DEVICE_MEMORY ? "cleanup-failed" : "already-flushed",
                               retire, alloc_size, result);
            return result;
         }

         flushed = true;
         bool retry = false;
         const VkResult reclaim = darwin_reclaim_failed_bomap(dev, retire, alloc_size, kr, pressure_epoch, &retry);
         if (reclaim != VK_SUCCESS)
            return reclaim;
         if (!retry)
            return result;
         retrying_bomap = true;
         continue;
      }
      if (retrying_bomap)
         darwin_trace_bomap("retry-mapped", retire, alloc_size, KERN_SUCCESS);
      handle = reply.handle;
      if (native_va)
         iova = mapped.iova;
      if (lazy_vma)   /* its address now goes with the BO (darwin_bo_finish), not with the VMA */
         lazy_vma->msm.backs_lazy_bo = true;
      break;
   }

   uint32_t gem_handle = (uint32_t)handle;
   struct tu_bo *bo = tu_device_lookup_bo(dev, gem_handle);
   assert(bo && bo->gem_handle == 0);

   name = tu_debug_bos_add(dev, size, name);

   *bo = (struct tu_bo) {
      .gem_handle = gem_handle,
      .size = size,
      .iova = iova,
      .name = name,
      .refcnt = 1,
      .implicit_sync = !!(flags & TU_BO_ALLOC_IMPLICIT_SYNC),
      .base = base,
      .unique_id = handle,
   };
   bo->darwin_handle = handle;
   bo->darwin_alloc_size = cacheable ? alloc_size : 0;
   bo->darwin_gpu_access = gpu_access;
   if (reused && cached_mapping) {
      bo->map = cached_mapping;
      bo->darwin_token = cached_token;
      bo->never_unmap = true;
   }

   tu_dump_bo_init(dev, bo);
   darwin_check_bo_live(bo, true);
   TU_RMV(bo_allocate, dev, bo);

   if (grow_commands && native_va && !reused && (!read_only || protect_native_bo))
      darwin_report_grow_access(bo, protect_native_bo);

   darwin_trace_large_bo(reused ? "allocation-from-cache" : "allocation-new",
                         retire, handle, alloc_size, size);
   *out_bo = bo;
   if (flags & TU_BO_ALLOC_INTERNAL_RESOURCE) {
      TU_RMV(internal_resource_create, dev, bo);
      TU_RMV(resource_name, dev, bo, name);
   }
   return VK_SUCCESS;
}

/* VK_EXT_external_memory_host: the kernel pins the caller's pages (an IOSurface's) as a BO, which is then mapped into the GPU like any
 * other. The CPU keeps the caller's own mapping, so there is no CPU-map token and the BO is "mapped" at the caller's pointer. */
static VkResult
darwin_bo_init_host(struct tu_device *dev, struct tu_bo **out_bo, void *pointer, uint64_t size)
{
   if (!(dw.params.flags & NativeAdrenoParamsHostImport))
      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);
   VkResult collected = darwin_collect_retired(dev);
   if (collected != VK_SUCCESS)
      return collected;
   uint64_t iova;
   VkResult result = darwin_allocate_iova(size, 0, TU_BO_ALLOC_NO_FLAGS, &iova);
   if (result != VK_SUCCESS)
      return result;

   NativeAdrenoAbiBoImport import = {.address = (uint64_t)(uintptr_t)pointer, .bytes = size};
   NativeAdrenoAbiBoAllocReply reply = {};
   kern_return_t kr = dw_call(NativeAdrenoMethodBoImport, &import, sizeof(import), &reply, sizeof(reply));
   if (kr != KERN_SUCCESS) {
      darwin_free_iova(iova, size);
      return vk_errorf(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE, "BoImport failed: 0x%x", kr);
   }
   NativeAdrenoAbiBoMap map = {.handle = reply.handle, .iova = iova, .permissions = 3u, .writeback = 0, .shareability = 2};
   NativeAdrenoAbiBoMapReply mapped = {};
   uint32_t pressure_epoch = 0;
   kr = dw_call(NativeAdrenoMethodBoMap, &map, sizeof(map), &mapped, sizeof(mapped), &pressure_epoch);
   if (pressure_epoch)
      darwin_observe_host_pressure(static_cast<struct darwin_retire_state *>(dev->darwin_retire), pressure_epoch);
   if (kr != KERN_SUCCESS) {
      VkResult result = darwin_map_failure(dev, reply.handle, iova, size, kr);
      if (kr == kIOReturnNoMemory && dwv_uses_xnudrm())
         darwin_trace_bomap("host-import-map-failed",
                           (struct darwin_retire_state *)dev->darwin_retire, size, result);
      return result;
   }

   uint32_t gem_handle = (uint32_t)reply.handle;
   struct tu_bo *bo = tu_device_lookup_bo(dev, gem_handle);
   assert(bo && bo->gem_handle == 0);
   *bo = (struct tu_bo) {
      .gem_handle = gem_handle,
      .size = size,
      .iova = iova,
      .name = tu_debug_bos_add(dev, size, "host import"),
      .refcnt = 1,
      .unique_id = reply.handle,
   };
   bo->darwin_handle = reply.handle;
   bo->darwin_token = 0;
   bo->map = pointer;
   bo->never_unmap = true;
   tu_dump_bo_init(dev, bo);
   darwin_check_bo_live(bo, true);
   TU_RMV(bo_allocate, dev, bo);
   *out_bo = bo;
   return VK_SUCCESS;
}

static VkResult
darwin_bo_init_dmabuf(struct tu_device *dev, struct tu_bo **out_bo,
                      uint64_t size, enum tu_bo_alloc_flags flags, int prime_fd)
{
   /* Darwin has no dmabuf; the later equivalent is an IOSurface import. */
   return vk_error(dev, VK_ERROR_FEATURE_NOT_PRESENT);
}

static int
darwin_bo_export_dmabuf(struct tu_device *dev, struct tu_bo *bo)
{
   return -1;
}

static VkResult
darwin_bo_map(struct tu_device *dev, struct tu_bo *bo, void *placed_addr)
{
   if (darwin_private_command_bo(bo)) {
      if (placed_addr)
         return vk_error(dev, VK_ERROR_MEMORY_MAP_FAILED);
      const bool track_commands = bo->darwin_gpu_access == tu_darwin_gpu_access::private_pipeline;
      auto *store = darwin_private_commands::create(dev, bo->darwin_alloc_size ? bo->darwin_alloc_size : bo->size,
                                                     track_commands);
      if (!store)
         return vk_error(dev, VK_ERROR_OUT_OF_HOST_MEMORY);
      bo->map = store->recording();
      bo->never_unmap = true;
      TU_RMV(bo_map, dev, bo);
      return VK_SUCCESS;
   }

   if (dw.virtgpu) {
      /* The kernel maps the BO's pages into this task write-back (the host imports them IO-coherent) and unmaps them at BoFree. */
      void *address = NULL;
      uint64_t bytes = 0;
      kern_return_t kr = placed_addr ? kIOReturnUnsupported : dwv_map(bo->darwin_handle, &address, &bytes);
      if (kr != KERN_SUCCESS || bytes < bo->size)
         return vk_errorf(dev, VK_ERROR_MEMORY_MAP_FAILED, "virtio-gpu BO map failed: 0x%x", kr);
      bo->map = address;
      bo->darwin_token = 0;
      bo->never_unmap = true;
      TU_RMV(bo_map, dev, bo);
      return VK_SUCCESS;
   }
   NativeAdrenoAbiBoCpuMap req = {.handle = bo->darwin_handle};
   NativeAdrenoAbiBoCpuMapReply reply = {};
   kern_return_t kr = dw_call(NativeAdrenoMethodBoCpuMap, &req, sizeof(req), &reply, sizeof(reply));
   if (kr != KERN_SUCCESS)
      return vk_errorf(dev, VK_ERROR_MEMORY_MAP_FAILED, "BoCpuMap failed: 0x%x", kr);

   mach_vm_address_t address = (mach_vm_address_t)(uintptr_t)placed_addr;
   mach_vm_size_t length = 0;
   /* IOUserClient::mapClientMemory64 takes the cache mode from THESE flags, not from the descriptor the driver returns, so a plain
    * kIOMapAnywhere would give a cached mapping of memory the GPU reads non-cacheable. Write combine is Normal non-cacheable: the
    * GPU sees CPU writes after a barrier, and memcpy/unaligned stores stay legal (device-memory mappings fault on those). */
   /* With IO-coherent BOs (the kernel reports NativeAdrenoParamsOwnedCoherent) the GPU maps the pages write-back inner-shareable, so the CPU
    * view is a write-back one too: a write-combined view of a page the GPU snoops and the kernel's cacheable alias would disagree. */
   uint32_t options = (placed_addr ? 0 : kIOMapAnywhere) |
                      ((dw.params.flags & NativeAdrenoParamsOwnedCoherent) ? kIOMapCopybackCache : kIOMapWriteCombineCache);
   kr = IOConnectMapMemory64(dw.conn, reply.token, mach_task_self(), &address, &length, options);
   if (kr != KERN_SUCCESS || !address || length < bo->size) {
      NativeAdrenoAbiBoCpuUnmap undo = {.handle = bo->darwin_handle, .token = reply.token};
      dw_call(NativeAdrenoMethodBoCpuUnmap, &undo, sizeof(undo), NULL, 0);
      return vk_errorf(dev, VK_ERROR_MEMORY_MAP_FAILED, "IOConnectMapMemory64 failed: 0x%x", kr);
   }

   bo->map = (void *)(uintptr_t)address;
   bo->darwin_token = reply.token;
   /* The mapping belongs to the kernel descriptor; tu_bo_unmap() must not munmap() it. It goes away in bo_finish. */
   bo->never_unmap = true;
   TU_RMV(bo_map, dev, bo);
   return VK_SUCCESS;
}

static void
darwin_bo_allow_dump(struct tu_device *dev, struct tu_bo *bo)
{
}

static void
darwin_bo_set_metadata(struct tu_device *dev, struct tu_bo *bo, void *metadata,
                       uint32_t metadata_size)
{
   if (metadata_size > NativeAdrenoAbiMetadataBytes)
      return;
   NativeAdrenoAbiMetadata req = {.handle = bo->darwin_handle, .bytes = metadata_size};
   memcpy(req.text, metadata, metadata_size);
   dw_call(NativeAdrenoMethodSetMetadata, &req, sizeof(req), NULL, 0);
}

static int
darwin_bo_get_metadata(struct tu_device *dev, struct tu_bo *bo, void *metadata,
                       uint32_t metadata_size)
{
   NativeAdrenoAbiMetadata req = {.handle = bo->darwin_handle,
                                  .bytes = MIN2(metadata_size, NativeAdrenoAbiMetadataBytes)};
   NativeAdrenoAbiMetadata reply = {};
   if (dw_call(NativeAdrenoMethodGetMetadata, &req, sizeof(req), &reply, sizeof(reply)) != KERN_SUCCESS)
      return -1;
   memcpy(metadata, reply.text, MIN2(reply.bytes, metadata_size));
   return 0;
}

/* Waits until every submission made so far has retired, so a freed buffer cannot still be in flight. The kernel also
 * retires completed jobs itself; this only covers the window before the GPU passes the last fence. */
static VkResult
darwin_wait_idle(struct tu_device *dev)
{
   pthread_mutex_lock(&dw.lock);
   uint64_t last = dw.last_fence;
   pthread_mutex_unlock(&dw.lock);
   if (last)
      return dw_wait_fence_locked_free(dev, last, UINT64_MAX);   /* the kernel's hangcheck ends a hang */
   return VK_SUCCESS;
}

static void
darwin_bo_finish(struct tu_device *dev, struct tu_bo *bo)
{
   assert(bo->gem_handle);

   u_rwlock_rdlock(&dev->dma_bo_lock);

   if (!p_atomic_dec_zero(&bo->refcnt)) {
      u_rwlock_rdunlock(&dev->dma_bo_lock);
      return;
   }

   struct tu_bo *companion = darwin_take_pipeline_companion(bo);
   darwin_check_bo_live(bo, false);
   tu_debug_bos_del(dev, bo);
   tu_dump_bo_del(dev, bo);

   if (bo->map && (bo->darwin_token || darwin_private_command_bo(bo)))
      TU_RMV(bo_unmap, dev, bo);
   TU_RMV(bo_destroy, dev, bo);

   /* The BO structs live in a sparse array, indexed by handle: zero the entry to mark it free, and before the handle can go back. The
    * sweeps below may cache or free it at once (its fence done), and from then another thread's allocation can take the handle and
    * its entry; zeroed after that, the entry it zeroed was that new, live BO's. Its command streams then read address 0 (the
    * submission refused, the device lost) or, its entry taken again, another BO's (the GPU ran that BO's memory): an Adreno 840 under
    * GFXBench Aztec did both, the CP faulting on addresses no BO had and frames "completing" at 1500 fps. */
   /* The GPU holds its own uploaded bytes. Release the CPU writer immediately
    * after the last owner; only the native allocation enters retirement. */
   if (darwin_private_command_bo(bo) && bo->map) {
      free(darwin_private_commands::from_recording(bo->map));
      bo->map = nullptr;
   }
   const struct darwin_retired_bo record = {
      bo->darwin_handle, bo->iova, bo->darwin_alloc_size ? bo->darwin_alloc_size : bo->size,
      bo->map, 0, bo->darwin_token, bo->darwin_alloc_size != 0, bo->darwin_gpu_access,
   };
   memset(bo, 0, sizeof(*bo));

   struct darwin_retire_state *retire = (struct darwin_retire_state *)dev->darwin_retire;
   pthread_mutex_lock(&retire->lock);
   darwin_trace_large_bo("retiring", retire, record.handle, record.size, retire->count);
   darwin_reap_locked(dev, retire);
   if (retire->count == retire->capacity && retire->failure == VK_SUCCESS) {
      /* The ring grows, its records in order from the head. */
      const unsigned capacity = retire->capacity ? retire->capacity * 2 : 64;
      struct darwin_retired_bo *entries = (struct darwin_retired_bo *)calloc(capacity, sizeof(*entries));
      if (entries) {
         for (unsigned i = 0; i < retire->count; ++i)
            entries[i] = retire->entries[(retire->head + i) % retire->capacity];
         free(retire->entries);
         retire->entries = entries;
         retire->capacity = capacity;
         retire->head = 0;
      }
   }
   if (retire->count < retire->capacity) {
      pthread_mutex_lock(&dw.lock);
      uint64_t fence = dw.last_fence;
      pthread_mutex_unlock(&dw.lock);
      unsigned slot = (retire->head + retire->count) % retire->capacity;
      retire->entries[slot] = record;
      retire->entries[slot].fence = fence;
      ++retire->count;
      ++retire->enqueued;
      darwin_reap_locked(dev, retire);
   } else if (retire->failure == VK_SUCCESS) {
      /* No reusable range is reported on error. The kernel still owns the handle
       * and view; connection teardown must drain them, even if this record cannot fit. */
      retire->failure = vk_device_set_lost(&dev->vk, "deferred BO queue cannot grow; retaining native allocation");
   }
   darwin_arm_idle_trim(retire);
   pthread_mutex_unlock(&retire->lock);

   u_rwlock_rdunlock(&dev->dma_bo_lock);
   if (companion)
      tu_bo_finish(dev, companion);
}

/* ---- submissions ---- */

struct tu_darwin_queue_submit {
   struct util_dynarray commands; /* NativeAdrenoAbiSubmitBuffer */
   struct util_dynarray starts;   /* uint8_t for each command: a kernel submission may begin with it (darwin_entry_sets_thread) */
   dwc_ib_record *ib_records;     /* Optional, bounded snapshot when roots enter the submit. */
};

static void *
darwin_submit_create(struct tu_device *device)
{
   return vk_zalloc(&device->vk.alloc, sizeof(struct tu_darwin_queue_submit), 8,
                    VK_SYSTEM_ALLOCATION_SCOPE_DEVICE);
}

static void
darwin_submit_finish(struct tu_device *device, void *_submit)
{
   struct tu_darwin_queue_submit *submit = (struct tu_darwin_queue_submit *)_submit;
   util_dynarray_fini(&submit->commands);
   util_dynarray_fini(&submit->starts);
   free(submit->ib_records);
   vk_free(&device->vk.alloc, submit);
}

/* The stream's first packet is a CP_THREAD_CONTROL: it names the thread and the concurrent binning state itself, as every
 * command buffer does since a7xx (tu_init_hw). Its later chunks, and the streams queued beside a command buffer (trace, autotune),
 * do not. */
static bool
darwin_entry_sets_thread(const struct tu_cs_entry *entry)
{
   if (!entry->bo->map || entry->size < 2 * sizeof(uint32_t))
      return false;
   const uint32_t *words = (const uint32_t *)((const char *)entry->bo->map + entry->offset);
   return words[0] == pm4_pkt7_hdr(CP_THREAD_CONTROL, 1);
}

static void
darwin_submit_add_entries(struct tu_device *device, void *_submit,
                          struct tu_cs_entry *entries, unsigned num_entries)
{
   struct tu_darwin_queue_submit *submit = (struct tu_darwin_queue_submit *)_submit;
   const unsigned old_count =
      util_dynarray_num_elements(&submit->commands, NativeAdrenoAbiSubmitBuffer);
   if (!old_count && num_entries && dwc_ib_process_enabled() && darwin_xnudrm_sync_ibs())
      submit->ib_records = (dwc_ib_record *)calloc(dwc_ib_max_roots, sizeof(*submit->ib_records));
   uint8_t *starts = (uint8_t *)util_dynarray_grow(&submit->starts, uint8_t, num_entries);
   for (unsigned i = 0; i < num_entries; i++)
      starts[i] = i == 0 && darwin_entry_sets_thread(&entries[0]);
   NativeAdrenoAbiSubmitBuffer *cmds = (NativeAdrenoAbiSubmitBuffer *)
      util_dynarray_grow(&submit->commands, NativeAdrenoAbiSubmitBuffer, num_entries);
   for (unsigned i = 0; i < num_entries; i++) {
      cmds[i] = (NativeAdrenoAbiSubmitBuffer) {
         .handle = entries[i].bo->darwin_handle,
         .iova = entries[i].bo->iova + entries[i].offset,
         .bytes = entries[i].size,
      };
   }

   if (submit->ib_records && old_count < dwc_ib_max_roots) {
      const unsigned saved = MIN2(num_entries, dwc_ib_max_roots - old_count);
      std::lock_guard<std::mutex> guard(dwc_lock);
      for (unsigned i = 0; i < saved; ++i)
         submit->ib_records[old_count + i] =
            ib_book.lookup(cmds[i].handle, entries[i].offset, cmds[i].bytes);
   }
}

static unsigned
darwin_check_submit_streams(const NativeAdrenoAbiSubmitBuffer *commands,
                            unsigned count, bool sync_ibs, dwc_invalid &first_invalid,
                            const dwc_ib_record *submitted_records = nullptr,
                            uint64_t pipeline_witness_iova = 0,
                            darwin_command_batch *uploads = nullptr)
{
   std::lock_guard<std::mutex> guard(dwc_lock);
   dwc_seen_streams seen;
   unsigned bad = 0;
   for (unsigned i = 0; i < count; i++) {
      const NativeAdrenoAbiSubmitBuffer &cmd = commands[i];
      struct tu_bo *bo = dwc_find(cmd.iova, cmd.bytes);
      if (!bo || bo->darwin_handle != cmd.handle) {
         ++bad;
         if (first_invalid.kind == dwc_invalid_kind::none) {
            const dwc_invalid_kind kind = bo ? dwc_invalid_kind::root_handle_mismatch :
                                              dwc_invalid_kind::missing_root;
            first_invalid = {kind, i, 0, false, 0, 0, cmd.iova, cmd.iova, cmd.bytes};
         }
         if (dwc_reported++ < 20)
            mesa_loge("TU_DARWIN_CHECK_IBS: submitted stream 0x%" PRIx64
                      " (+0x%" PRIx64 ") has no matching live BO", cmd.iova, cmd.bytes);
      } else if (bo->map) {
         const uint32_t *words =
            (const uint32_t *)((const char *)bo->map + (cmd.iova - bo->iova));
         dwc_ib_lineage lineage = {};
         if (sync_ibs && dwc_ib_process_enabled() && first_invalid.kind == dwc_invalid_kind::none) {
            lineage.captured = true;
            lineage.handle = cmd.handle;
            lineage.offset = cmd.iova - bo->iova;
            lineage.bytes = cmd.bytes;
            lineage.validation_generation = ib_book.generation(cmd.handle);
            const auto current = ib_book.lookup(cmd.handle, lineage.offset, cmd.bytes);
            lineage.validation_record_id = current.serial;
            lineage.recorded = current;
            if (submitted_records && i < dwc_ib_max_roots) {
               lineage.submitted_record_id = submitted_records[i].serial;
               if (lineage.submitted_record_id)
                  lineage.recorded = submitted_records[i];
            }
         }
         bad += dwc_scan(words, cmd.bytes / sizeof(*words), cmd.iova, 0,
                         seen, sync_ibs, i, first_invalid, lineage.captured ? &lineage : nullptr,
                         pipeline_witness_iova, bo, uploads);
      } else if (darwin_private_command_bo(bo)) {
         ++bad;
         if (first_invalid.kind == dwc_invalid_kind::none)
            first_invalid = {dwc_invalid_kind::private_dependency, i, 0, false,
                             0, 0, cmd.iova, cmd.iova, cmd.bytes};
      }
   }
   return bad;
}

static void
darwin_submit_add_bind(struct tu_device *device, void *_submit,
                       struct tu_sparse_vma *vma, uint64_t vma_offset,
                       struct tu_bo *bo, uint64_t bo_offset, uint64_t size)
{
   UNREACHABLE("sparse binding is not supported by the NativeAdreno kernel client");
}

/* ---- synchronization: a sync is either signaled, unsignaled, or pending on one kernel fence ---- */

enum darwin_sync_state {
   DARWIN_SYNC_UNSIGNALED,
   DARWIN_SYNC_SIGNALED,
   DARWIN_SYNC_FENCE,
};

struct vk_darwin_sync {
   struct vk_sync vk;
   enum darwin_sync_state state;
   uint32_t fence;
};

static VkResult
vk_darwin_sync_init(struct vk_device *device, struct vk_sync *sync, uint64_t initial_value)
{
   struct vk_darwin_sync *s = container_of(sync, struct vk_darwin_sync, vk);
   s->state = initial_value ? DARWIN_SYNC_SIGNALED : DARWIN_SYNC_UNSIGNALED;
   s->fence = 0;
   return VK_SUCCESS;
}

static void
vk_darwin_sync_finish(struct vk_device *device, struct vk_sync *sync)
{
}

static VkResult
vk_darwin_sync_reset(struct vk_device *device, struct vk_sync *sync)
{
   struct vk_darwin_sync *s = container_of(sync, struct vk_darwin_sync, vk);
   s->state = DARWIN_SYNC_UNSIGNALED;
   s->fence = 0;
   return VK_SUCCESS;
}

static VkResult
vk_darwin_sync_move(struct vk_device *device, struct vk_sync *dst, struct vk_sync *src)
{
   struct vk_darwin_sync *d = container_of(dst, struct vk_darwin_sync, vk);
   struct vk_darwin_sync *s = container_of(src, struct vk_darwin_sync, vk);
   d->state = s->state;
   d->fence = s->fence;
   s->state = DARWIN_SYNC_UNSIGNALED;
   s->fence = 0;
   return VK_SUCCESS;
}

static VkResult
darwin_sync_wait(struct tu_device *device, struct vk_darwin_sync *s, uint64_t abs_timeout_ns)
{
   if (s->state == DARWIN_SYNC_UNSIGNALED) {
      /* Wait for the sync to resolve to a submission first (no wait-before-signal support in the kernel). */
      if (abs_timeout_ns == 0)
         return VK_TIMEOUT;

      pthread_mutex_lock(&device->submit_mutex);
      /* os_time_get_nano() is monotonic but Darwin condition variables wait on the realtime clock. */
      struct timespec abstime;
      {
         uint64_t now = os_time_get_nano();
         uint64_t relative = abs_timeout_ns > now ? abs_timeout_ns - now : 0;
         clock_gettime(CLOCK_REALTIME, &abstime);
         uint64_t nsec = (uint64_t)abstime.tv_nsec + relative % 1000000000ull;
         abstime.tv_sec += relative / 1000000000ull + nsec / 1000000000ull;
         abstime.tv_nsec = nsec % 1000000000ull;
      }
      while (s->state == DARWIN_SYNC_UNSIGNALED) {
         int ret;
         if (abs_timeout_ns == UINT64_MAX)
            ret = pthread_cond_wait(&device->timeline_cond, &device->submit_mutex);
         else
            ret = pthread_cond_timedwait(&device->timeline_cond, &device->submit_mutex, &abstime);
         if (ret != 0) {
            assert(ret == ETIMEDOUT);
            pthread_mutex_unlock(&device->submit_mutex);
            return VK_TIMEOUT;
         }
      }
      pthread_mutex_unlock(&device->submit_mutex);
   }

   switch (s->state) {
   case DARWIN_SYNC_SIGNALED:
      return VK_SUCCESS;
   case DARWIN_SYNC_FENCE:
      return dw_wait_fence_locked_free(device, s->fence, abs_timeout_ns);
   default:
      return VK_TIMEOUT;
   }
}

static VkResult
vk_darwin_sync_wait(struct vk_device *_device, struct vk_sync *sync, uint64_t wait_value,
                    enum vk_sync_wait_flags wait_flags, uint64_t abs_timeout_ns)
{
   struct tu_device *device = container_of(_device, struct tu_device, vk);
   struct vk_darwin_sync *s = container_of(sync, struct vk_darwin_sync, vk);

   if (wait_flags & VK_SYNC_WAIT_PENDING)
      return VK_SUCCESS;

   return darwin_sync_wait(device, s, abs_timeout_ns);
}

static VkResult
vk_darwin_sync_wait_many(struct vk_device *_device, uint32_t wait_count,
                         const struct vk_sync_wait *waits,
                         enum vk_sync_wait_flags wait_flags, uint64_t abs_timeout_ns)
{
   struct tu_device *device = container_of(_device, struct tu_device, vk);

   if (wait_flags & VK_SYNC_WAIT_PENDING)
      return VK_SUCCESS;

   if (wait_flags & VK_SYNC_WAIT_ANY) {
      /* Poll every sync in turn until one is done or the deadline passes. */
      for (;;) {
         for (uint32_t i = 0; i < wait_count; i++) {
            struct vk_darwin_sync *s = container_of(waits[i].sync, struct vk_darwin_sync, vk);
            const VkResult result = darwin_sync_wait(device, s, 0);
            if (result != VK_TIMEOUT)
               return result;
         }
         if (abs_timeout_ns != UINT64_MAX && os_time_get_nano() >= abs_timeout_ns)
            return VK_TIMEOUT;
         usleep(200);
      }
   }

   for (uint32_t i = 0; i < wait_count; i++) {
      struct vk_darwin_sync *s = container_of(waits[i].sync, struct vk_darwin_sync, vk);
      VkResult result = darwin_sync_wait(device, s, abs_timeout_ns);
      if (result != VK_SUCCESS)
         return result;
   }
   return VK_SUCCESS;
}

const struct vk_sync_type vk_darwin_sync_type = {
   .size = sizeof(struct vk_darwin_sync),
   .features = (enum vk_sync_features)
               (VK_SYNC_FEATURE_BINARY |
                VK_SYNC_FEATURE_GPU_WAIT |
                VK_SYNC_FEATURE_GPU_MULTI_WAIT |
                VK_SYNC_FEATURE_CPU_WAIT |
                VK_SYNC_FEATURE_CPU_RESET |
                VK_SYNC_FEATURE_WAIT_ANY |
                VK_SYNC_FEATURE_WAIT_PENDING),
   .init = vk_darwin_sync_init,
   .finish = vk_darwin_sync_finish,
   .reset = vk_darwin_sync_reset,
   .move = vk_darwin_sync_move,
   .wait = vk_darwin_sync_wait,
   .wait_many = vk_darwin_sync_wait_many,
};

static void
darwin_note_fence(uint64_t fence)
{
   if (dw.inflight_count == 8) {
      memmove(dw.inflight, dw.inflight + 1, 7 * sizeof(dw.inflight[0]));
      dw.inflight_count = 7;
   }
   dw.inflight[dw.inflight_count++] = fence;
   dw.last_fence = fence;
}

static const char *
dwc_invalid_kind_name(dwc_invalid_kind kind)
{
   switch (kind) {
   case dwc_invalid_kind::none: return "none";
   case dwc_invalid_kind::missing_root: return "missing-root";
   case dwc_invalid_kind::root_handle_mismatch: return "root-handle-mismatch";
   case dwc_invalid_kind::invalid_header: return "invalid-header";
   case dwc_invalid_kind::truncated_command: return "truncated-command";
   case dwc_invalid_kind::indirect_buffer: return "indirect-buffer";
   case dwc_invalid_kind::draw_state: return "draw-state";
   case dwc_invalid_kind::index_buffer: return "index-buffer";
   case dwc_invalid_kind::indirect_arguments: return "indirect-arguments";
   case dwc_invalid_kind::indirect_count: return "indirect-count";
   case dwc_invalid_kind::private_dependency: return "private-dependency";
   }
   return "unknown";
}

static void
dwc_ib_format_sample(char (&text)[9], const dwc_ib_sample &sample, unsigned i)
{
   if (sample.mask & (1u << i))
      snprintf(text, sizeof(text), "%08x", sample.words[i]);
   else
      strcpy(text, "-");
}

static void
dwc_ib_report_lineage(struct tu_device *dev, const dwc_invalid &ib)
{
   const auto &line = ib.lineage;
   if (!line.captured)
      return;
   const char *source = line.recorded.serial ?
      (line.recorded.source == dwc_ib_source::grow ? "grow" : "substream") : "untracked";
   char sample[2][3][9];
   for (unsigned i = 0; i < 2; ++i) {
      dwc_ib_format_sample(sample[i][0], line.recorded.sample, i);
      dwc_ib_format_sample(sample[i][1], line.pre_flush, i);
      dwc_ib_format_sample(sample[i][2], line.post_flush, i);
   }
   os_log_error(OS_LOG_DEFAULT,
                "YUDI_DARWIN_IB_LINEAGE v=1 dev=%{public}p ib_root=%u ib_level=%u "
                "ib_stream=0x%llx bo_handle=0x%llx bo_offset=%llu ib_bytes=%llu sync=1 "
                "source=%{public}s emit_gen=%llu check_gen=%llu record_id=%llu submit_record_id=%llu sample_record_id=%llu "
                "sample0=%{public}s,%{public}s,%{public}s sample16466=%{public}s,%{public}s,%{public}s "
                "prev_present=%u prev_dword=%u prev_header=0x%08x prev_count=%u",
                dev, ib.root_index, ib.level, (unsigned long long)ib.stream_iova,
                (unsigned long long)line.handle, (unsigned long long)line.offset,
                (unsigned long long)line.bytes, source,
                (unsigned long long)line.recorded.generation, (unsigned long long)line.validation_generation,
                (unsigned long long)line.validation_record_id, (unsigned long long)line.submitted_record_id,
                (unsigned long long)line.recorded.serial,
                sample[0][0], sample[0][1], sample[0][2], sample[1][0], sample[1][1], sample[1][2],
                (unsigned)line.previous_present, line.previous_dword, line.previous_header,
                line.previous_count);
   if (ib.level && line.parent_stream) {
      os_log_error(OS_LOG_DEFAULT,
                   "YUDI_DARWIN_IB_EDGE v=1 dev=%{public}p ib_root=%u ib_level=%u "
                   "ib_stream=0x%llx bo_handle=0x%llx parent_stream=0x%llx "
                   "parent_dword=%u parent_header=0x%08x parent_opcode=0x%x",
                   dev, ib.root_index, ib.level, (unsigned long long)ib.stream_iova,
                   (unsigned long long)line.handle, (unsigned long long)line.parent_stream,
                   line.parent_dword, line.parent_header, (line.parent_header >> 16) & 0x7f);
   }
}

static void
dwc_pipeline_report_witness(struct tu_device *dev, const dwc_invalid &ib)
{
   if (!ib.pipeline_witness)
      return;
   const uint8_t *samples[] = {ib.pipeline_before, ib.pipeline_after};
   const char *phases[] = {"before-existing-flush", "after-existing-flush"};
   for (unsigned i = 0; i < ARRAY_SIZE(samples); ++i) {
      char bytes[2 * dwc_pipeline_witness_bytes + 1];
      static constexpr char digits[] = "0123456789abcdef";
      for (size_t j = 0; j < dwc_pipeline_witness_bytes; ++j) {
         bytes[2 * j] = digits[samples[i][j] >> 4];
         bytes[2 * j + 1] = digits[samples[i][j] & 0xf];
      }
      bytes[sizeof(bytes) - 1] = '\0';
      os_log_error(OS_LOG_DEFAULT,
                   "YUDI_DARWIN_PIPELINE_WITNESS v=1 dev=%{public}p ib_stream=0x%llx "
                   "bo_handle=0x%llx bo_offset=%llu emit_gen=%llu phase=%{public}s hex=%{public}s",
                   dev, (unsigned long long)ib.stream_iova,
                   (unsigned long long)ib.lineage.handle, (unsigned long long)ib.lineage.offset,
                   (unsigned long long)ib.lineage.recorded.generation, phases[i], bytes);
   }
}

static void
dwc_grow_report_witness(struct tu_device *dev, const dwc_invalid &ib)
{
   if (!ib.grow_witness.captured)
      return;

   static std::atomic<bool> reported{false};
   if (reported.exchange(true, std::memory_order_relaxed))
      return;

   const auto &grow = ib.grow_witness;
   const uint32_t *samples[] = {grow.before, grow.after};
   const char *phases[] = {"before-existing-flush", "after-existing-flush"};
   for (unsigned i = 0; i < ARRAY_SIZE(samples); ++i) {
      const auto *words = samples[i];
      os_log_error(OS_LOG_DEFAULT,
                   "YUDI_DARWIN_GROW_WITNESS v=1 dev=%{public}p ib_root=%u ib_stream=0x%llx "
                   "bo_handle=0x%llx bo_offset=%llu ib_bytes=%llu emit_gen=%llu record_id=%llu "
                   "phase=%{public}s dword132_emitted=0x%08x dword132_validated=0x%08x "
                   "dwords127_132=%08x,%08x,%08x,%08x,%08x,%08x",
                   dev, ib.root_index, (unsigned long long)ib.stream_iova,
                   (unsigned long long)ib.lineage.handle, (unsigned long long)ib.lineage.offset,
                   (unsigned long long)ib.lineage.bytes,
                   (unsigned long long)ib.lineage.recorded.generation,
                   (unsigned long long)ib.lineage.recorded.serial,
                   phases[i], grow.emitted, ib.header,
                   words[0], words[1], words[2], words[3], words[4], words[5]);
   }
}

static bool
darwin_report_submit_loss(struct tu_device *dev, const char *stage, uint32_t status,
                          uint64_t before, uint64_t observed, const dwc_invalid *first_invalid = nullptr)
{
   auto *retire = static_cast<struct darwin_retire_state *>(dev->darwin_retire);
   if (!retire || __atomic_exchange_n(&retire->submit_loss_reported, true, __ATOMIC_RELAXED))
      return false;
   if (first_invalid) {
      const auto &ib = *first_invalid;
      os_log_error(OS_LOG_DEFAULT,
                   "YUDI_DARWIN_LOSS stage=%{public}s dev=%{public}p status=0x%x before=%llu observed=%llu "
                   "ib_kind=%{public}s ib_root=%u ib_level=%u ib_packet=%u ib_dword=%u ib_header=0x%08x "
                   "ib_stream=0x%llx ib_address=0x%llx ib_bytes=%llu",
                   stage, dev, status, (unsigned long long)before, (unsigned long long)observed,
                   dwc_invalid_kind_name(ib.kind), ib.root_index, ib.level, (unsigned)ib.has_packet,
                   ib.dword, ib.header, (unsigned long long)ib.stream_iova,
                   (unsigned long long)ib.address, (unsigned long long)ib.bytes);
      dwc_ib_report_lineage(dev, ib);
      dwc_pipeline_report_witness(dev, ib);
      dwc_grow_report_witness(dev, ib);
      return true;
   }
   os_log_error(OS_LOG_DEFAULT,
                "YUDI_DARWIN_LOSS stage=%{public}s dev=%{public}p status=0x%x before=%llu observed=%llu",
                stage, dev, status, (unsigned long long)before, (unsigned long long)observed);
   return true;
}

/* One kernel submission of up to NativeAdrenoAbiMaxBuffers indirect buffers; while the kernel's ring has no room (kIOReturnBusy, as msm
 * waits for ring space) it waits for this client's oldest job, or yields when none is in flight. */
static VkResult
darwin_submit_chunk(struct tu_queue *queue, const NativeAdrenoAbiSubmitBuffer *entries,
                    unsigned count, uint32_t *fence)
{
   struct tu_device *dev = queue->device;
   NativeAdrenoAbiSubmit req = {};
   req.buffer_count = count;
   req.queue = 0;
   for (unsigned i = 0; i < count; i++)
      req.buffers[i] = entries[i];

   for (;;) {
      NativeAdrenoAbiSubmitReply reply = {};
      /* All devices share transport queue 0. Publish the accepted fence in
       * submission order, under the same lock used to capture a BO's tail. */
      pthread_mutex_lock(&dw.lock);
      kern_return_t kr = dw_call(NativeAdrenoMethodSubmit, &req, sizeof(req), &reply, sizeof(reply));
      if (kr == KERN_SUCCESS)
         darwin_note_fence(reply.fence);
      const uint64_t oldest = kr == kIOReturnBusy && dw.inflight_count ? dw.inflight[0] : 0;
      pthread_mutex_unlock(&dw.lock);

      if (kr == KERN_SUCCESS) {
         *fence = (uint32_t)reply.fence;
         return VK_SUCCESS;
      }
      if (kr != kIOReturnBusy) {
         darwin_report_submit_loss(dev, "submit-ioctl", kr, 0, count);
         return vk_device_set_lost(&dev->vk, "submit failed: 0x%x", kr);
      }

      if (!oldest) {
         sched_yield();
      } else {
         const VkResult waited = dw_wait_fence_locked_free(dev, oldest, UINT64_MAX);
         if (waited != VK_SUCCESS) {
            darwin_report_submit_loss(dev, "submit-ring-wait", waited, 0, oldest);
            return vk_device_set_lost(&dev->vk, "submit: waiting for ring space failed");
         }
      }
   }
}

/* The Metal bridge samples this worker-local counter around vkQueueSubmit.
 * Only the local pre-submit validator increments it, before recording loss. */
static thread_local uint64_t darwin_local_submit_loss_serial;

extern "C" uint64_t yudi_darwin_local_submit_loss_serial(void);
extern "C" __attribute__((visibility("default"))) uint64_t
yudi_darwin_local_submit_loss_serial(void)
{
   return darwin_local_submit_loss_serial;
}

static VkResult darwin_device_check_status(struct tu_device *device);

static VkResult
darwin_queue_submit(struct tu_queue *queue, void *_submit,
                    struct vk_sync_wait *waits, uint32_t wait_count,
                    struct vk_sync_signal *signals, uint32_t signal_count,
                    struct tu_u_trace_submission_data *u_trace_submission_data)
{
   struct tu_darwin_queue_submit *submit = (struct tu_darwin_queue_submit *)_submit;
   struct tu_device *dev = queue->device;

   /* virtio GPU: a submission the host refused, or a GPU reset KGSL blamed on this context, shows only in the shmem's counters
    * (GetStatus reads them there, no call): KGSL skips a reset context's later work and still retires its timestamps, so every
    * fence after it completes at once with nothing drawn -- an Adreno 840 ran GFXBench Aztec at 1300 fps, "OK", after one CP
    * fault. The device is lost at the next submission instead of only at a vkWaitForFences. */
   if (dw.virtgpu) {
      VkResult status = darwin_device_check_status(dev);
      if (status != VK_SUCCESS)
         return status;
   }

   /* Every client submits to the kernel's one ring, which runs jobs in order, and each job's prologue flushes and invalidates the GPU
    * caches and waits for idle (NativeAdrenoRing::emitPrologue) before its buffers run. A wait on a sync already resolved to a ring
    * fence is therefore met by the ring itself, as msm_gem_submit() skips fences of the submitting ring's own context: the CPU does
    * not wait for that work to complete. A sync not yet resolved (wait-before-signal) is waited for until it is submitted, never for
    * its completion. */
   for (uint32_t i = 0; i < wait_count; i++) {
      struct vk_darwin_sync *s = container_of(waits[i].sync, struct vk_darwin_sync, vk);
      /* tu_queue_submit() holds submit_mutex here (tu_queue.cc), which the wait releases while it sleeps. */
      while (s->state == DARWIN_SYNC_UNSIGNALED)
         pthread_cond_wait(&dev->timeline_cond, &dev->submit_mutex);
   }

   uint32_t fence = 0;
   const unsigned total = util_dynarray_num_elements(&submit->commands, NativeAdrenoAbiSubmitBuffer);
   if (total) {
      const NativeAdrenoAbiSubmitBuffer *all =
         util_dynarray_element(&submit->commands, NativeAdrenoAbiSubmitBuffer, 0);
      /* Publish CPU-written XnuDrm streams after submit waits resolve. Check
       * all entries together so a shared draw state is cleaned only once. */
      const bool sync_ibs = darwin_xnudrm_sync_ibs();
      const int check_mode = darwin_check_mode();
      const bool publish_commands = tu_darwin_private_commands_enabled();
      darwin_command_batch uploads(dev);
      if (sync_ibs || check_mode) {
         dwc_invalid first_invalid;
         const unsigned bad = darwin_check_submit_streams(all, total, sync_ibs, first_invalid,
                                                           submit->ib_records,
                                                            darwin_pipeline_witness_iova(dev),
                                                            publish_commands ? &uploads : nullptr);
         if (bad && (sync_ibs || check_mode >= 2)) {
            const bool first_loss =
               darwin_report_submit_loss(dev, "submit-validation", KERN_SUCCESS, total, bad, &first_invalid);
            if (first_loss && !vk_device_is_lost(&dev->vk))
               ++darwin_local_submit_loss_serial;
            return vk_device_set_lost(&dev->vk, "Darwin command stream validation failed: %u invalid packets or buffer ranges",
                                      bad);
         }
      }

      const VkResult published = uploads.publish();
      if (published != VK_SUCCESS)
         return published;

      const uint8_t *starts = util_dynarray_element(&submit->starts, uint8_t, 0);
      for (unsigned at = 0, count; at < total; at += count) {
         count = MIN2(total - at, (unsigned)NativeAdrenoAbiMaxBuffers);
         /* More buffers than one kernel submission takes: it ends where the next buffer begins a command buffer, never inside
          * one. Between two submissions the kernel's ring commands name both threads again with concurrent binning on
          * (CP_THREAD_CONTROL BOTH, no CONCURRENT_BIN_DISABLE), and another context's work may run. A command buffer's later
          * chunk begun there is executed by BV as well as BR, until its next thread control: BV, with nothing set up for it,
          * stops for good at the first cache event or blit, and BR waits for it at that thread control ("GPU hang detected",
          * an Adreno 840 at 5 to 10 % of the starts of a guest's compositor, whose first frames submit a few hundred buffers
          * at once: every one of 13 KGSL snapshots of it has a submission of exactly 128 buffers, the last a full chunk,
          * before the stuck one). */
         if (at + count < total) {
            unsigned end = at + count;
            while (end > at && !starts[end])
               end--;
            if (end > at) {
               count = end - at;
            } else {
               static bool warned;
               if (!warned) {
                  warned = true;
                  mesa_logw("darwin: %u command buffers' streams with no beginning among them: a kernel submission ends inside one",
                            count);
               }
            }
         }
         uint32_t chunk_fence = 0;
         VkResult result = darwin_submit_chunk(queue, all + at, count, &chunk_fence);
         if (result != VK_SUCCESS)
            return result;
         fence = chunk_fence;
         uploads.submitted(fence);
      }
      p_atomic_set(&queue->fence, fence);
   } else {
      /* Nothing to run: the signals resolve with the last earlier submission. */
      fence = p_atomic_read(&queue->fence) > 0 ? (uint32_t)p_atomic_read(&queue->fence) : 0;
   }

   for (uint32_t i = 0; i < signal_count; i++) {
      struct vk_darwin_sync *s = container_of(signals[i].sync, struct vk_darwin_sync, vk);
      s->fence = fence;
      s->state = fence ? DARWIN_SYNC_FENCE : DARWIN_SYNC_SIGNALED;
   }

   if (u_trace_submission_data)
      u_trace_submission_data->gpu_ts_offset = 0;
   return VK_SUCCESS;
}

/* ---- device ---- */

/* VkDevice recovery may reuse this process's still-referenced transport.
 * Its shared status counter is cumulative across logical device lifetimes. */
static VkResult
darwin_init_fault_baseline(struct tu_device *dev)
{
   if (!dw.virtgpu)
      return VK_SUCCESS;

   NativeAdrenoAbiStatus reply = {};
   const kern_return_t kr = dw_call(NativeAdrenoMethodGetStatus, NULL, 0, &reply, sizeof(reply));
   if (kr == kIOReturnUnsupported)
      return VK_SUCCESS;
   if (kr != KERN_SUCCESS) {
      os_log_error(OS_LOG_DEFAULT, "YUDI_DARWIN_LOSS stage=status-baseline dev=%{public}p status=0x%x",
                   dev, kr);
      return vk_errorf(dev, VK_ERROR_INITIALIZATION_FAILED, "error reading initial GPU status: 0x%x", kr);
   }

   dev->fault_count = reply.faults;
   if (reply.faults)
      os_log(OS_LOG_DEFAULT, "YUDI_DARWIN_BASELINE dev=%{public}p faults=%llu",
             dev, (unsigned long long)reply.faults);
   return VK_SUCCESS;
}

static VkResult
darwin_device_init(struct tu_device *dev)
{
   dev->fd = -1;
   struct darwin_retire_state *retire = (struct darwin_retire_state *)
      vk_zalloc(&dev->vk.alloc, sizeof(*retire), 8, VK_SYSTEM_ALLOCATION_SCOPE_DEVICE);
   if (!retire)
      return vk_error(dev, VK_ERROR_OUT_OF_HOST_MEMORY);
   if (pthread_mutex_init(&retire->lock, NULL)) {
      vk_free(&dev->vk.alloc, retire);
      return vk_error(dev, VK_ERROR_INITIALIZATION_FAILED);
   }

   VkResult result = dw_get_connection(dev->physical_device->instance);
   if (result != VK_SUCCESS) {
      pthread_mutex_destroy(&retire->lock);
      vk_free(&dev->vk.alloc, retire);
      return result;
   }

   result = darwin_init_fault_baseline(dev);
   if (result != VK_SUCCESS) {
      dw_put_connection();
      pthread_mutex_destroy(&retire->lock);
      vk_free(&dev->vk.alloc, retire);
      return result;
   }

   dev->darwin_retire = retire;
   pthread_mutex_lock(&dw_lifetime_lock);
   darwin_stats_state = retire;
   pthread_mutex_unlock(&dw_lifetime_lock);
   darwin_watch_memory_pressure();
   retire->pressure_seen = p_atomic_read(&darwin_memory_pressure);
   darwin_start_idle_trim(dev, retire);
   return VK_SUCCESS;
}

static void
darwin_device_finish(struct tu_device *dev)
{
   struct darwin_retire_state *retire = (struct darwin_retire_state *)dev->darwin_retire;
   if (!retire)
      return;

   darwin_stop_idle_trim(retire);
   pthread_mutex_lock(&dw_lifetime_lock);
   if (darwin_stats_state == retire)
      darwin_stats_state = NULL;
   if (dw_users > 1) {
      /* The native connection remains open for its other users. Release
       * completed BOs now and leave uncertain releases owned by that context. */
      pthread_mutex_lock(&retire->lock);
      darwin_reap_locked(dev, retire);
      darwin_cache_flush(dev, retire);
      pthread_mutex_unlock(&retire->lock);
   }
   dw_put_connection_locked();
   pthread_mutex_unlock(&dw_lifetime_lock);

   if (debug_get_bool_option("TU_DARWIN_RETIRE_TRACE", false))
      mesa_logi("darwin BO retirement: enqueued=%llu reaped=%llu pending-at-close=%u pressure=%llu",
                (unsigned long long)retire->enqueued, (unsigned long long)retire->reaped,
                retire->count, (unsigned long long)retire->pressure_waits);
   if (debug_get_bool_option("TU_DARWIN_RETIRE_TRACE", false) && retire->trim_device)
      mesa_logi("darwin idle BO trim: retired=%llu evicted=%llu host_epoch=%u pressure_evicted=%llu pressure_bytes=%llu",
                (unsigned long long)retire->idle_reaped, (unsigned long long)retire->idle_evicted,
                p_atomic_read_relaxed(&retire->host_epoch_seen),
                (unsigned long long)retire->pressure_evicted,
                (unsigned long long)retire->pressure_evicted_bytes);
   if (retire->cache_stats.lookups)
      darwin_cache_log(retire);
   pthread_mutex_destroy(&retire->lock);
   free(retire->entries);
   free(retire->cache);
   vk_free(&dev->vk.alloc, retire);
   dev->darwin_retire = NULL;
}

static int
darwin_device_get_gpu_timestamp(struct tu_device *dev, uint64_t *ts)
{
   NativeAdrenoAbiTimestamp reply = {};
   if (dw_call(NativeAdrenoMethodGetTimestamp, NULL, 0, &reply, sizeof(reply)) != KERN_SUCCESS)
      return -1;
   *ts = reply.ticks;
   return 0;
}

static int
darwin_device_get_suspend_count(struct tu_device *dev, uint64_t *suspend_count)
{
   NativeAdrenoAbiStatus reply = {};
   if (dw_call(NativeAdrenoMethodGetStatus, NULL, 0, &reply, sizeof(reply)) != KERN_SUCCESS)
      *suspend_count = 0;
   else
      *suspend_count = reply.suspends;
   return 0;
}

static VkResult
darwin_device_check_status(struct tu_device *device)
{
   NativeAdrenoAbiStatus reply = {};
   kern_return_t kr = dw_call(NativeAdrenoMethodGetStatus, NULL, 0, &reply, sizeof(reply));
   if (kr == kIOReturnUnsupported)
      return VK_SUCCESS; /* counters not attached in this kernel */
   if (kr != KERN_SUCCESS) {
      darwin_report_submit_loss(device, "status-ioctl", kr, device->fault_count, 0);
      return vk_device_set_lost(&device->vk, "error getting GPU status: 0x%x", kr);
   }
   if (reply.faults != device->fault_count) {
      darwin_report_submit_loss(device, "status-counter", KERN_SUCCESS, device->fault_count, reply.faults);
      device->fault_count = reply.faults;
      return vk_device_set_lost(&device->vk, "GPU faulted or hung");
   }
   return VK_SUCCESS;
}

/* Lazily allocated memory only (has_lazy_bos; no sparse resources): the memory's GPU address at once, its BO made there by the first
 * pass that needs it (darwin_bo_init's lazy_vma), as the msm backend's set-IOVA path does. DroidVM: a memoryless texture -- a
 * transient attachment, which Metal keeps in tile memory -- took memory of its own, wired guest pages, though a pass that renders in
 * GMEM never touches it: the render server's memoryless targets held 45 MiB, the wallpaper's 4x MSAA ones 32. */
static VkResult
darwin_sparse_vma_init(struct tu_device *dev, struct vk_object_base *base,
                       struct tu_sparse_vma *out_vma, uint64_t *out_iova,
                       enum tu_sparse_vma_flags flags, uint64_t size, uint64_t client_iova)
{
   if (flags & TU_SPARSE_VMA_MAP_ZERO)
      return vk_error(dev, VK_ERROR_FEATURE_NOT_PRESENT);
   const enum tu_bo_alloc_flags bo_flags =
      (flags & TU_SPARSE_VMA_REPLAYABLE) ? TU_BO_ALLOC_REPLAYABLE : TU_BO_ALLOC_NO_FLAGS;
   if (dwv_uses_xnudrm())
      size = ALIGN_POT(size, os_page_size);
   out_vma->flags = flags;
   out_vma->msm.size = size;
   out_vma->msm.backs_lazy_bo = false;
   VkResult result = darwin_allocate_iova(size, client_iova, bo_flags, &out_vma->msm.iova);
   if (result == VK_SUCCESS)
      *out_iova = out_vma->msm.iova;
   return result;
}

static void
darwin_sparse_vma_finish(struct tu_device *dev, struct tu_sparse_vma *vma)
{
   if (!vma->msm.backs_lazy_bo)
      darwin_free_iova(vma->msm.iova, vma->msm.size);
}

static const struct tu_knl darwin_knl_funcs = {
   .name = "darwin",

   .device_init = darwin_device_init,
   .device_finish = darwin_device_finish,
   .device_get_gpu_timestamp = darwin_device_get_gpu_timestamp,
   .device_get_suspend_count = darwin_device_get_suspend_count,
   .device_check_status = darwin_device_check_status,
   .submitqueue_new = darwin_submitqueue_new,
   .submitqueue_close = darwin_submitqueue_close,
   .bo_init = darwin_bo_init,
   .bo_init_dmabuf = darwin_bo_init_dmabuf,
   .bo_init_host = darwin_bo_init_host,
   .bo_export_dmabuf = darwin_bo_export_dmabuf,
   .bo_map = darwin_bo_map,
   .bo_allow_dump = darwin_bo_allow_dump,
   .bo_finish = darwin_bo_finish,
   .bo_set_metadata = darwin_bo_set_metadata,
   .bo_get_metadata = darwin_bo_get_metadata,
   .submit_create = darwin_submit_create,
   .submit_finish = darwin_submit_finish,
   .submit_add_entries = darwin_submit_add_entries,
   .submit_add_bind = darwin_submit_add_bind,
   .queue_submit = darwin_queue_submit,
   .queue_wait_fence = darwin_queue_wait_fence,
   .sparse_vma_init = darwin_sparse_vma_init,
   .sparse_vma_finish = darwin_sparse_vma_finish,
};

VkResult
tu_knl_darwin_load(struct tu_instance *instance)
{
   if (instance->vk.enabled_extensions.KHR_display) {
      return vk_errorf(instance, VK_ERROR_INITIALIZATION_FAILED, "I can't KHR_display");
   }

   VkResult result = dw_get_connection(instance);
   if (result != VK_SUCCESS) {
      if (result != VK_ERROR_INCOMPATIBLE_DRIVER)
         mesa_loge("NativeAdreno: could not open the kernel client (%d)", result);
      return result;
   }

   struct tu_physical_device *device = (struct tu_physical_device *)
      vk_zalloc(&instance->vk.alloc, sizeof(*device), 8, VK_SYSTEM_ALLOCATION_SCOPE_INSTANCE);
   if (!device) {
      dw_put_connection();
      return vk_error(instance, VK_ERROR_OUT_OF_HOST_MEMORY);
   }

   const NativeAdrenoAbiDeviceInfo *info = &dw.info;
   if (dwv_uses_xnudrm() && info->chip_id == 0x07030002) {
      /* Use one system-memory rendering path on the hosted A725. The
       * virtual display does not need GMEM, UBWC, or a parallel binning
       * thread, and the host must present the same linear resources. */
      tu_env.debug.fetch_or(TU_DEBUG_SYSMEM | TU_DEBUG_NOUBWC |
                            TU_DEBUG_NO_CONCURRENT_BINNING | TU_DEBUG_NOLRZ,
                            std::memory_order_relaxed);
      mesa_logi("YUDI_DARWIN_A725_LINEAR_POLICY");
   }

   device->instance = instance;
   device->local_fd = -1;
   device->master_fd = -1;
   device->kgsl_dma_fd = -1;
   snprintf(device->fd_path, sizeof(device->fd_path), "NativeAdrenoGpu");

   device->dev_id.chip_id = info->chip_id;
   device->dev_id.gpu_id = ((info->chip_id >> 24) & 0xff) * 100 +
                           ((info->chip_id >> 16) & 0xff) * 10 +
                           ((info->chip_id >> 8) & 0xff);
   /* The chip id decodes to the Adreno family only for kgsl-style ids; the freedreno device table matches this chip by
    * chip id (0x43050a01) alone. */
   if (info->chip_id == 0x43050a01)
      device->dev_id.gpu_id = 740;
   device->gmem_size = debug_get_num_option("TU_GMEM", info->gmem_bytes);
   device->gmem_base = info->gmem_base;
   device->uche_trap_base = info->uche_trap_base;

   device->has_set_iova = !!(info->flags & NativeAdrenoDeviceClientIova);
   device->va_start = info->va_start;
   device->va_size = info->va_size;
   /* TU_DARWIN_LAZY_BOS=0: no lazily allocated memory type, as before (darwin_sparse_vma_init). */
   device->has_lazy_bos = device->has_set_iova && debug_get_bool_option("TU_DARWIN_LAZY_BOS", true);
   device->has_sparse = false;
   device->has_sparse_prr = false;
   device->has_raytracing = false;
   device->has_preemption = false;
   device->is_perf_cntr_selectable = false;
   device->has_cached_coherent_memory = !!(info->flags & NativeAdrenoDeviceCachedCoherent);
   device->has_host_import = !!(dw.params.flags & NativeAdrenoParamsHostImport);
   device->submitqueue_priority_count = dwv_enabled() ? dwv_priorities() : 1;

   device->ubwc_config.highest_bank_bit = info->highest_bank_bit;
   device->ubwc_config.bank_swizzle_levels = info->ubwc_swizzle;
   device->ubwc_config.macrotile_mode =
      info->macrotile_mode ? FDL_MACROTILE_8_CHANNEL : FDL_MACROTILE_4_CHANNEL;

   device->timeline_type = vk_sync_timeline_get_type(&vk_darwin_sync_type);
   device->sync_types[0] = &vk_darwin_sync_type;
   device->sync_types[1] = &device->timeline_type.sync;
   device->sync_types[2] = NULL;

   device->heap.size = tu_get_system_heap_size(device);
   device->heap.used = 0u;
   device->heap.flags = VK_MEMORY_HEAP_DEVICE_LOCAL_BIT;

   instance->knl = &darwin_knl_funcs;

   result = tu_physical_device_init(device, instance);
   dw_put_connection();
   if (result != VK_SUCCESS) {
      mesa_loge("NativeAdreno: tu_physical_device_init failed (%d)", result);
      vk_free(&instance->vk.alloc, device);
      return result;
   }

   list_addtail(&device->vk.link, &instance->vk.physical_devices.list);
   return VK_SUCCESS;
}
