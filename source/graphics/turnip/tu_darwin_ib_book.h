/* SPDX-License-Identifier: MIT */
#ifndef TU_DARWIN_IB_BOOK_H
#define TU_DARWIN_IB_BOOK_H

#include <stdint.h>

#include "tu_darwin_ib_lineage.h"

static constexpr unsigned dwc_ib_sample_dwords[] = {0, 16466};
static constexpr unsigned dwc_ib_max_roots = 64;

struct dwc_ib_sample {
   uint32_t words[2];
   unsigned mask;
};

static dwc_ib_sample
dwc_ib_take_sample(const uint32_t *words, uint32_t count)
{
   dwc_ib_sample sample = {};
   for (unsigned i = 0; i < 2; ++i) {
      if (dwc_ib_sample_dwords[i] < count) {
         sample.words[i] = words[dwc_ib_sample_dwords[i]];
         sample.mask |= 1u << i;
      }
   }
   return sample;
}

struct dwc_ib_record {
   uint64_t serial;
   uint64_t generation;
   uint64_t handle;
   uint64_t offset;
   uint64_t bytes;
   dwc_ib_source source;
   dwc_ib_sample sample;
};

struct dwc_ib_lineage {
   bool captured;
   bool previous_present;
   uint32_t previous_dword;
   uint32_t previous_header;
   uint32_t previous_count;
   uint64_t parent_stream;
   uint32_t parent_dword;
   uint32_t parent_header;
   uint64_t handle;
   uint64_t offset;
   uint64_t bytes;
   uint64_t validation_generation;
   uint64_t validation_record_id;
   uint64_t submitted_record_id;
   dwc_ib_record recorded;
   dwc_ib_sample pre_flush;
   dwc_ib_sample post_flush;
};

/* A collision makes the affected record unavailable. Callers hold dwc_lock. */
class dwc_ib_book {
   static constexpr unsigned slots = 4096;

   struct epoch {
      uint64_t handle;
      uint64_t generation;
   };

   epoch epochs[slots];
   dwc_ib_record records[slots];
   uint64_t next_generation;
   uint64_t next_record;

   static unsigned slot(uint64_t key)
   {
      key ^= key >> 33;
      key *= UINT64_C(0xff51afd7ed558ccd);
      key ^= key >> 33;
      return key % slots;
   }

   dwc_ib_record &record_slot(uint64_t handle, uint64_t offset, uint64_t bytes)
   {
      return records[slot(handle ^ ((offset >> 2) * 33) ^ ((bytes >> 2) * 257))];
   }

   void begin_generation(uint64_t handle)
   {
      epochs[slot(handle)] = {handle, ++next_generation};
   }

public:
   uint64_t generation(uint64_t handle) const
   {
      const auto &current = epochs[slot(handle)];
      return current.handle == handle ? current.generation : 0;
   }

   void invalidate(uint64_t handle)
   {
      if (generation(handle))
         begin_generation(handle);
   }

   void note(uint64_t handle, uint64_t offset, uint64_t bytes, dwc_ib_source source,
             dwc_ib_sample sample)
   {
      if (!generation(handle))
         begin_generation(handle);
      record_slot(handle, offset, bytes) =
         {++next_record, generation(handle), handle, offset, bytes, source, sample};
   }

   dwc_ib_record lookup(uint64_t handle, uint64_t offset, uint64_t bytes)
   {
      const auto &record = record_slot(handle, offset, bytes);
      if (!record.serial || record.handle != handle || record.offset != offset ||
          record.bytes != bytes || record.generation != generation(handle))
         return {};
      return record;
   }
};

#endif
