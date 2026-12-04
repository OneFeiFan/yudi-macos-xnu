#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# xnudrm_vkr_patch.py - make virglrenderer allocate host-visible memory from a
# physically contiguous dma-heap so the 16 KB macOS guest can map it.
import sys

def patch(path, old, new):
    s = open(path).read()
    n = s.count(old)
    if n != 1:
        print("ANCHOR_FAIL", path, n)
        sys.exit(1)
    open(path, "w").write(s.replace(old, new, 1))
    print("patched", path)

p = "src/venus/vkr_device_memory.c"
helper = '''#include <fcntl.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

/* xnulinux: host-visible memory must be physically contiguous for the 16 KB
 * macOS guest to map it; memfd and kgsl allocations are 4 KB scattered.
 * The 16 MB qcom,user-contig heap fills up instantly under WindowServer, so
 * try the larger DMA-heap CMA pools first and fall back in order.
 */
struct vkr_dmaheap_alloc {
   uint64_t len;
   uint32_t fd;
   uint32_t fd_flags;
   uint64_t heap_flags;
};

static const char *vkr_heap_paths[] = {
   "/dev/dma_heap/qcom,display",
   "/dev/dma_heap/qcom,demura",
   "/dev/dma_heap/qcom,qseecom",
   "/dev/dma_heap/qcom,adsp",
   "/dev/dma_heap/qcom,audio-ml",
   "/dev/dma_heap/qcom,user-contig",
   NULL,
};
static int vkr_heap_fds[8];
static int vkr_heap_init;

int
vkr_dmaheap_alloc_fd(size_t size)
{
   struct vkr_dmaheap_alloc a;
   int i;

   if (!vkr_heap_init) {
      for (i = 0; i < 8; i++)
         vkr_heap_fds[i] = -1;
      vkr_heap_init = 1;
   }
   if (!size)
      return -1;
   memset(&a, 0, sizeof(a));
   a.len = (size + 16383) & ~(uint64_t)16383;
   a.fd_flags = O_RDWR | O_CLOEXEC;
   for (i = 0; vkr_heap_paths[i] && i < 8; i++) {
      if (vkr_heap_fds[i] == -2)
         continue;
      if (vkr_heap_fds[i] < 0) {
         vkr_heap_fds[i] = open(vkr_heap_paths[i], O_RDONLY | O_CLOEXEC);
         if (vkr_heap_fds[i] < 0) {
            vkr_heap_fds[i] = -2;
            continue;
         }
      }
      if (ioctl(vkr_heap_fds[i], _IOWR('H', 0x0, struct vkr_dmaheap_alloc), &a) == 0)
         return (int)a.fd;
   }
   return -1;
}
'''
patch(p, '#include "vkr_physical_device.h"\n',
      '#include "vkr_physical_device.h"\n\n' + helper)

old2 = '   if ((property_flags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) && !res_info) {\n'
new2 = old2 + '''      /* xnulinux: use a physically contiguous dma-heap for host-visible
       * memory so the 16 KB guest can map it; the fallbacks below allocate
       * 4 KB scattered pages (memfd, kgsl).
       */
      int contig_fd = vkr_dmaheap_alloc_fd(alloc_info->allocationSize);
      if (contig_fd >= 0) {
         int import_fd = os_dupfd_cloexec(contig_fd);
         if (import_fd < 0) {
            close(contig_fd);
         } else {
            if (export_info) {
               VkBaseInStructure *prev_of_export_info = vkr_find_prev_struct(
                  alloc_info, VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO);
               prev_of_export_info->pNext = export_info->pNext;
               export_info = NULL;
            }
            local_import_info = (VkImportMemoryFdInfoKHR){
               .sType = VK_STRUCTURE_TYPE_IMPORT_MEMORY_FD_INFO_KHR,
               .pNext = alloc_info->pNext,
               .fd = import_fd,
               .handleType = VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT,
            };
            alloc_info->pNext = &local_import_info;
            valid_fd_types = 1 << VIRGL_RESOURCE_FD_DMABUF;
            udmabuf_fd = contig_fd;
         }
      }
      if (udmabuf_fd < 0) {
'''
patch(p, old2, new2)

old3 = '''         alloc_info->pNext = &local_import_info;
         valid_fd_types = 1 << VIRGL_RESOURCE_FD_DMABUF;
      }
   }

   if (export_info) {'''
new3 = '''         alloc_info->pNext = &local_import_info;
         valid_fd_types = 1 << VIRGL_RESOURCE_FD_DMABUF;
      }
      }
   }

   if (export_info) {'''
patch(p, old3, new3)

p = "src/venus/vkr_device_memory.h"
patch(p, 'void\nvkr_context_init_device_memory_dispatch(struct vkr_context *ctx);',
      'int vkr_dmaheap_alloc_fd(size_t size);\n\nvoid\nvkr_context_init_device_memory_dispatch(struct vkr_context *ctx);')

p = "src/venus/vkr_context.c"
old5 = '''   int fd = os_create_anonymous_file(blob_size, "vkr-shmem");
   if (fd < 0)
      return false;'''
new5 = '''   int fd = vkr_dmaheap_alloc_fd(blob_size);
   bool dmaheap = fd >= 0;
   fprintf(stderr, "vkr-shm: res=%u size=%llu heap_fd=%d\\n", res_id,
           (unsigned long long)blob_size, fd);
   if (fd < 0) {
      fd = os_create_anonymous_file(blob_size, "vkr-shmem");
      fprintf(stderr, "vkr-shm: memfd=%d\\n", fd);
   }
   if (fd < 0)
      return false;'''
patch(p, old5, new5)

old5b = '''   *out_blob = (struct virgl_context_blob){
      .type = VIRGL_RESOURCE_FD_SHM,'''
new5b = '''   fprintf(stderr, "vkr-shm: ok fd=%d dmaheap=%d\\n", fd, dmaheap);
   *out_blob = (struct virgl_context_blob){
      .type = dmaheap ? VIRGL_RESOURCE_FD_DMABUF : VIRGL_RESOURCE_FD_SHM,'''
patch(p, old5b, new5b)

# make errno visible and log which blob path is chosen
patch(p, '#include <sys/mman.h>\n', '#include <errno.h>\n#include <stdio.h>\n#include <sys/mman.h>\n')

old6 = '''   /* blob_id == 0 does not refer to an existing VkDeviceMemory, but implies a shm
    * allocation. It is logically contiguous and it can be exported.
    */
   if (!blob_id && blob_flags == VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE)
      return vkr_context_create_resource_from_shm(ctx, res_id, blob_size, out_blob);'''
new6 = '''   /* blob_id == 0 does not refer to an existing VkDeviceMemory, but implies a shm
    * allocation. It is logically contiguous and it can be exported.
    */
   fprintf(stderr, "vkr-blob: res=%u blob_id=%llu size=%llu flags=%#x\\n", res_id,
           (unsigned long long)blob_id, (unsigned long long)blob_size, blob_flags);
   if (!blob_id && blob_flags == VIRGL_RENDERER_BLOB_FLAG_USE_MAPPABLE)
      return vkr_context_create_resource_from_shm(ctx, res_id, blob_size, out_blob);'''
patch(p, old6, new6)

# log the command type when a CS decode error kills the ring (diagnostic)
p = "src/venus/vkr_ring.c"
old7 = '''   while (vkr_cs_decoder_has_command(dec)) {
      vn_dispatch_command(&ring->dispatch);
      if (vkr_cs_decoder_get_fatal(dec)) {
         vkr_log("ring_submit_cmd: vn_dispatch_command failed");
'''
new7 = '''   while (vkr_cs_decoder_has_command(dec)) {
      const uint8_t *cmd_start = dec->cur;
      vn_dispatch_command(&ring->dispatch);
      if (vkr_cs_decoder_get_fatal(dec)) {
         uint32_t cmd_type = 0;
         if (cmd_start && cmd_start + sizeof(cmd_type) <= buffer + size)
            memcpy(&cmd_type, cmd_start, sizeof(cmd_type));
         vkr_log("ring_submit_cmd: vn_dispatch_command failed (ring %u cmd_type %u)",
                 ring->id, cmd_type);
'''
patch(p, old7, new7)

print("XNUDRM_VKR_PATCHED")
