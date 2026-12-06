/* SPDX-License-Identifier: MIT */

/* The original pipeline BO owns its command-only companion. Raw shader
 * constants and private command publication use distinct physical pages. */
static std::map<const struct tu_bo *, struct tu_bo *> darwin_pipeline_companions;
static std::mutex darwin_pipeline_create_lock;

static struct tu_bo *
darwin_pipeline_companion(const struct tu_bo *bo)
{
   /* Callers hold dwc_lock. */
   auto it = darwin_pipeline_companions.find(bo);
   return it == darwin_pipeline_companions.end() ? nullptr : it->second;
}

VkResult
tu_darwin_begin_pipeline_commands(struct tu_device *dev, struct tu_bo *bo, uint32_t offset,
                                  size_t bytes, bool writable, uint32_t **recording, uint64_t *iova)
{
   if (!bo || bo->darwin_gpu_access != tu_darwin_gpu_access::shared_pipeline || !bytes)
      return VK_SUCCESS;
   if (writable || (offset | bytes) % sizeof(uint32_t) || offset > bo->size ||
       bytes > bo->size - offset)
      return vk_error(dev, VK_ERROR_INITIALIZATION_FAILED);

   struct tu_bo *companion;
   {
      std::lock_guard<std::mutex> guard(dwc_lock);
      companion = darwin_pipeline_companion(bo);
   }
   if (!companion) {
      /* The original BO is owned throughout command recording. Never hold
       * the registry lock while the normal BO allocation registers the pair. */
      std::lock_guard<std::mutex> create(darwin_pipeline_create_lock);
      {
         std::lock_guard<std::mutex> guard(dwc_lock);
         companion = darwin_pipeline_companion(bo);
      }
      if (!companion) {
         VkResult result = tu_bo_init_new(dev, NULL, &companion, bo->size,
            (enum tu_bo_alloc_flags)(TU_BO_ALLOC_GPU_READ_ONLY | TU_BO_ALLOC_PIPELINE_COMMANDS),
            "pipeline command companion");
         if (result != VK_SUCCESS)
            return result;
         result = tu_bo_map(dev, companion, NULL);
         if (result != VK_SUCCESS) {
            tu_bo_finish(dev, companion);
            return result;
         }
         {
            std::lock_guard<std::mutex> guard(dwc_lock);
            darwin_pipeline_companions.emplace(bo, companion);
         }
         static std::atomic<bool> reported{false};
         if (!reported.load(std::memory_order_relaxed) &&
             !reported.exchange(true, std::memory_order_relaxed)) {
            os_log(OS_LOG_DEFAULT,
                   "YUDI_DARWIN_PIPELINE_COMPANION raw_iova=0x%llx raw_bytes=%llu "
                   "command_iova=0x%llx backing_bytes=%llu first_offset=%u reserved_bytes=%llu",
                   (unsigned long long)bo->iova, (unsigned long long)bo->size,
                   (unsigned long long)companion->iova,
                   (unsigned long long)(companion->darwin_alloc_size ? companion->darwin_alloc_size : companion->size),
                   offset, (unsigned long long)bytes);
         }
      }
   }
   *recording = reinterpret_cast<uint32_t *>(static_cast<uint8_t *>(companion->map) + offset);
   *iova = companion->iova + offset;
   return VK_SUCCESS;
}

VkResult
tu_darwin_end_pipeline_commands(struct tu_device *dev, struct tu_cs_entry *entry,
                                const uint32_t *recording, uint64_t iova)
{
   if (entry->bo->darwin_gpu_access == tu_darwin_gpu_access::shared_pipeline && entry->size) {
      std::lock_guard<std::mutex> guard(dwc_lock);
      struct tu_bo *companion = darwin_pipeline_companion(entry->bo);
      if (!companion || !companion->map || entry->offset > companion->size ||
          entry->size > companion->size - entry->offset || (entry->offset | entry->size) % sizeof(uint32_t) ||
          iova != companion->iova + entry->offset ||
          recording != reinterpret_cast<const uint32_t *>(static_cast<uint8_t *>(companion->map) + entry->offset))
         return vk_error(dev, VK_ERROR_INITIALIZATION_FAILED);
      auto *store = darwin_private_commands::from_recording(companion->map);
      store->mark_recorded(entry->offset, entry->size);
      entry->bo = companion;
   }
   tu_darwin_ib_note_record(*entry, dwc_ib_source::substream);
   return VK_SUCCESS;
}

void
tu_darwin_reset_pipeline_commands(const struct tu_bo *bo)
{
   if (bo->darwin_gpu_access != tu_darwin_gpu_access::shared_pipeline)
      return;

   std::lock_guard<std::mutex> guard(dwc_lock);
   if (struct tu_bo *companion = darwin_pipeline_companion(bo)) {
      auto *store = darwin_private_commands::from_recording(companion->map);
      store->reset_recorded();
      if (dwc_ib_process_enabled())
         ib_book.invalidate(companion->darwin_handle);
   }
}

static struct tu_bo *
darwin_take_pipeline_companion(const struct tu_bo *bo)
{
   if (bo->darwin_gpu_access != tu_darwin_gpu_access::shared_pipeline)
      return nullptr;

   std::lock_guard<std::mutex> guard(dwc_lock);
   auto it = darwin_pipeline_companions.find(bo);
   if (it == darwin_pipeline_companions.end())
      return nullptr;
   struct tu_bo *companion = it->second;
   darwin_pipeline_companions.erase(it);
   return companion;
}
