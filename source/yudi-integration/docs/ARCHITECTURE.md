# 架构

xnulinux 把 XNU 作为 Linux 的可加载模块运行（`fki` 内建 + `xnu.ko`）。本仓库在其之上增加
GPU 直通与显示通道，全部通过 fki 的 hostcall 接口完成，不需要 virtio-gpu 硬件。

```
┌──────────────────────────── 访客：macOS 27 ────────────────────────────┐
│  Metal 应用 / WindowServer                                              │
│    │ metal2vulkan（xnulinux 的 xnu-cpu-metal）                          │
│    ▼                                                                    │
│  Vulkan ICD: libvulkan_virtio（Mesa Venus 客户端 + IOKit libxnudrm）    │
│    │ XnuDrm kext：命令环、dmabuf 导入、fence                            │
└────┼───────────────────────────────────────────────────────────────────┘
     │ /dev/xnu-hostcall（misc 10:125，ioctl: 提交/等待/映射）
┌────▼──────────────────────────── 宿主：Linux ──────────────────────────┐
│  vgpu_daemon                                                            │
│    │ virglrenderer 1.3.0（Venus 渲染器，WORKER_PROCESS）                │
│    │  ├─ virgl-N-gpu_ren 子进程：每 context 一个                         │
│    ▼                                                                    │
│  Turnip（kgsl winsys）→ /dev/kgsl-3d0 → Adreno GPU                     │
│                                                                         │
│  连续内存：dma-heap（qcom,display / demura / qseecom / adsp / …）       │
└─────────────────────────────────────────────────────────────────────────┘
```

## 关键组成

### 1. fki hostcall（上游 xnulinux 提供）

- 访客 XNU 通过 `LINUX64_CALL_HOSTCALL` 把请求写入 `/dev/xnu-hostcall`；
- 宿主守护进程读取请求并回写应答；`vgpu_daemon` 实现这套协议的 GPU 部分；
- 所有大块内存映射要求 **16K 对齐/整数倍**（访客页大小 16K，宿主 4K）。

### 2. vgpu_daemon

- 打开 `/dev/xnu-hostcall`（带重试，容忍启动竞态）；
- 为每个访客 context 创建 virglrenderer context，桥接命令环与资源；
- proxy 子进程（`virgl_render_server`）看门狗：异常退出时让守护进程重启；
- 由 `daemon_supervisor.sh` 外层循环兜底。

### 3. virglrenderer Venus-on-xnudrm（`host/virglrenderer`）

- vkr 的共享内存（ring/reply）**必须放在连续内存**：补丁改用 dma-heap 分配并以
  `VIRGL_RESOURCE_FD_DMABUF` 暴露给访客；
- `vkAllocateMemory(HOST_VISIBLE)` 从 dma-heap 分配，再以 DMA_BUF 导入 Turnip；
- 失败日志附带 `cmd_type`，便于定位。

### 4. 连续内存与 DTB

- 可用的 dma-heap：`qcom,display`(12)、`qcom,demura`(13)、`qcom,qseecom`(10)、
  `qcom,adsp`(5)、`qcom,audio-ml`(14)、`qcom,user-contig`(6)；
- `fdt_patch.py` 在 vendor_boot 的 DTB 里扩增 `non_secure_display_region` /
  `demura_heap_region` / `user_contig_region`，把 CmaTotal 提升到 ~1.1 GB；
- 访客 6 GB 方案：boot cmdline `mem=8G fki.carve_base=0x9A0000000 fki.carve_mb=6400`，
  `xnu.ko` 参数 `ram_mb=6000`。

### 5. 访客 ICD 与显示

- `libvulkan_virtio.dylib` 是 Mesa 的 Venus 客户端（上游 xnulinux `gpu/venus` 构建），
  在访客里以 `VT_ICD=<path>` 直接 `dlopen`，无需 Vulkan loader；
- `XnuDisplay` kext 把帧写到宿主文件 `fb.raw`（1280×800，约 16ms 节奏）；
  原有显示是 fbview 应用读取该文件。

### 6. 显示通道（二选一）

- **fbview**：直接呈现 `fb.raw`；
- **Anland**（`anland/`）：`mac-anland-bridge` 把 `fb.raw` 拷入 Anland 消费者的 dmabuf，
  并把触摸/键盘翻译回 XnuInput；Linux 侧同一通道跑 KWin/Plasma（Anland 后端）。
  display_daemon 只有一个生产者槽，两者互斥。

## 数据流要点

| 方向 | 机制 |
|---|---|
| GPU 命令 | 访客 XnuDrm 环 → hostcall → daemon → virglrenderer → Turnip |
| 显存 | 宿主动态分配 dma-heap dmabuf，fd 传给访客导入 |
| 显示帧 | `XnuDisplay` → `fb.raw` → fbview 或 Anland 桥 |
| 输入 | Anland/注入脚本 → evdev 记录 → `input-in` → XnuInput kext |
| 控制台 | `console-in` 追加（fki 按偏移顺序读，只能追加） |
