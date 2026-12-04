/* SPDX-License-Identifier: MIT */
#ifndef TU_DARWIN_PRIVATE_COMMANDS_H
#define TU_DARWIN_PRIVATE_COMMANDS_H

#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* The recording area is authoritative. The mirror remembers completed host
 * uploads even when a command is submitted again while the GPU is reading it. */
struct alignas(16) darwin_private_commands {
   uint64_t last_fence;
   const void *owner;
   size_t bytes;

   static darwin_private_commands *create(const void *owner, size_t capacity, bool track_recording = false)
   {
      if (!capacity || capacity % (64 * sizeof(uint32_t)) ||
          capacity > (SIZE_MAX - sizeof(darwin_private_commands)) / 3)
         return nullptr;

      const size_t bitmaps = track_recording ? 2 : 1;
      const size_t size = sizeof(darwin_private_commands) + 2 * capacity + bitmaps * (capacity / 32);
      auto *store = static_cast<darwin_private_commands *>(calloc(1, size));
      if (store) {
         store->owner = owner;
         store->bytes = capacity;
      }
      return store;
   }

   static darwin_private_commands *from_recording(void *recording)
   {
      return static_cast<darwin_private_commands *>(recording) - 1;
   }

   uint8_t *recording()
   {
      return reinterpret_cast<uint8_t *>(this + 1);
   }

   uint8_t *mirror()
   {
      return recording() + bytes;
   }

   uint64_t *valid_words()
   {
      return reinterpret_cast<uint64_t *>(mirror() + bytes);
   }

   uint64_t *recorded_words()
   {
      return valid_words() + bytes / (64 * sizeof(uint32_t));
   }

   void mark_recorded(size_t offset, size_t size)
   {
      for_each_mask(recorded_words(), offset, size,
                    [](uint64_t &word, uint64_t mask) { word |= mask; });
   }

   bool was_recorded(size_t offset, size_t size)
   {
      if (!size || (offset | size) % sizeof(uint32_t) || offset > bytes || size > bytes - offset)
         return false;
      bool covered = true;
      for_each_mask(recorded_words(), offset, size,
                    [&](uint64_t &word, uint64_t mask) { covered &= (word & mask) == mask; });
      return covered;
   }

   void reset_recorded()
   {
      memset(recorded_words(), 0, bytes / 32);
   }

   enum class comparison { same, new_span, overlaps };

   comparison compare(size_t offset, size_t size)
   {
      bool all_valid = true;
      bool any_valid = false;
      for_each_mask(valid_words(), offset, size, [&](uint64_t &word, uint64_t mask) {
         all_valid &= (word & mask) == mask;
         any_valid |= (word & mask) != 0;
      });
      if (all_valid && !memcmp(recording() + offset, mirror() + offset, size))
         return comparison::same;
      return any_valid ? comparison::overlaps : comparison::new_span;
   }

   void forget(size_t offset, size_t size)
   {
      for_each_mask(valid_words(), offset, size, [](uint64_t &word, uint64_t mask) { word &= ~mask; });
   }

   void remember(size_t offset, size_t size)
   {
      memcpy(mirror() + offset, recording() + offset, size);
      for_each_mask(valid_words(), offset, size, [](uint64_t &word, uint64_t mask) { word |= mask; });
   }

private:
   template<typename Fn>
   void for_each_mask(uint64_t *bitmap, size_t offset, size_t size, Fn apply)
   {
      const size_t first = offset / sizeof(uint32_t);
      const size_t end = first + size / sizeof(uint32_t);
      for (size_t at = first; at < end;) {
         const size_t block = at / 64;
         const unsigned start_bit = at % 64;
         const size_t block_end = (block + 1) * 64;
         const size_t next = end < block_end ? end : block_end;
         const uint64_t mask = (UINT64_MAX << start_bit) & (UINT64_MAX >> (block_end - next));
         apply(bitmap[block], mask);
         at = next;
      }
   }
};

#endif
