# host/virglrenderer

virglrenderer 1.3.0 的 **Venus-on-xnudrm** 补丁与构建脚本（MIT）。

`xnudrm_vkr_patch.py` 对上游 virglrenderer 1.3.0 做以下修改：

1. vkr shm 路径改用连续内存堆（dma-heap），并以 `VIRGL_RESOURCE_FD_DMABUF` 返回；
2. `vkAllocateMemory(HOST_VISIBLE)` 从 dma-heap 分配并通过
   `VkImportMemoryFdInfoKHR` + `DMA_BUF` 导入 Turnip；
3. `vkr_ring` 失败日志附带 `cmd_type`，便于诊断。

`build_virgl130.sh` 下载/解包源码、应用补丁并安装到 `/opt/virgl`
（`libvirglrenderer.so.1.11.0` 由 `start_daemon2.sh` 通过 `LD_LIBRARY_PATH` 使用）。
