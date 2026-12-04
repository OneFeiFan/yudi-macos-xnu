# GPU 技术记录（脱敏整理版）

本文汇总把 macOS 的 GPU 链路在 xnulinux 上跑通时遇到的关键问题、根因与修复，
供复现与排查参考。逐日操作日志不在此列。

## 目标链路

`Metal → metal2vulkan → Venus ICD → XnuDrm kext → fki hostcall → vgpu_daemon →
virglrenderer（Venus）→ Turnip（kgsl）→ Adreno`

## 关键问题与修复

### 1. 启动竞态：`VkResultCode(-3)`

- 现象：访客 WindowServer 初始化 Vulkan 失败，daemon 侧无请求。
- 根因：daemon 与访客谁先就绪不确定；hostcall 设备打开失败即退出。
- 修复：daemon 打开 `/dev/xnu-hostcall` 带重试（最多 ~5 分钟）；启动顺序改为
  daemon 先行、访客后启；`daemon_supervisor.sh` 外层兜底重启。

### 2. 16K 访客页 vs 4K 宿主页

- 现象：XnuDrm 映射返回 `0xe00002bd`。
- 根因：访客按 16K 页映射，宿主是 4K 页；每段 range 必须 16K 对齐且长度为整数倍，
  4K 散页必然失败。
- 修复：所有共享内存（ring/reply/显存）改用**连续内存**（dma-heap），并按 16K 对齐。

### 3. 连续内存不足与 CM

- 现象：窗口动画期大量 8MB blob 分配，user-contig 堆（16MB）很快耗尽。
- 修复：
  - daemon 侧多堆回退：`display → demura → qseecom → adsp → audio-ml → user-contig`；
  - `host/boot/fdt_patch.py` 扩增 vendor_boot DTB 里的 CMA 区域：
    `non_secure_display_region` 512MB、`demura_heap_region` 256MB、`user_contig_region` 64MB；
    合成后 CmaTotal ≈ 1096MB。15 分钟重度拖窗浸泡后 FB 占用回 0，16MB 分配仍可用。
  - 曾尝试 768MB display 区域：区域未建成且 CmaTotal 反降，回退到 512MB。

### 4. 访客 6GB 内存

- 失败方案：`mem=10G` + `fki.carve_mb=6400`（基址 0xA65400000）导致 insmod 时内核崩溃——
  固件 EFI 内存表虚报高地址区域，fki 逐 2MB 校验越界。
- 可行方案：`mem=8G` + `fki.carve_base=0x9A0000000` + `fki.carve_mb=6400`，
  `xnu.ko` `ram_mb=6000`；fki 实际映射约 6086MiB，访客 `hw.memsize≈6.39GB`。

### 5. Venus reply-shmem 竞态（未根治）

- 现象：偶发 `vkCreateInstance resulted in CS error` / `vn_dispatch_command failed`，
  ring 置 `VK_RING_STATUS_FATAL_BIT_MESA` 后访客 Mesa `abort()`；命中 WindowServer
  自身 context 时会锁屏（进程重启）。
- 根因：上游 `vkr_cs_encoder_acquire` 在 reply stream 为 NULL 时静默置 fatal，
  reply-shmem 生命周期存在竞态。
- 处理：`vkr_ring.c` 失败日志附带 `cmd_type`；daemon/proxy 看门狗；无法根治（上游问题）。

### 6. 显示与帧拷贝

- `XnuDisplay`（1280×800）经 `fb.raw` 交宿主；帧拷贝均值约 1.5–1.9ms，0 dropped；
- 静止桌面约 1 fps 刷新，有变化时按 16ms 节奏；
- `xnu.sh ui` 里的 `am force-stop com.xn.fbview` 会触发 macOS 锁屏；启动/重连请用
  "只起 fbserve.sh + `am start`" 的温和方式。

### 7. Anland 显示通道（见 `docs/ANLAND.md`）

- chroot 的 `/sys` 必须是真 sysfs（否则 Mesa loader 失败 → dmabuf 导入 `EGL_BAD_PARAMETER`）；
- Android toybox 不支持 bind mount，用 KernelSU busybox；
- App 的 su 探测可能 EACCES → `use_root=false` 直连 socket；
- GPU 用户态用支持 kgsl 的 Mesa（官方预编译 Mesa 27 + kgsl 三件套）；
- KWin 构建：仓库 `producers/kde/Debian13_v5/build.sh`（Debian 13 chroot，`ANLAND_INSTALL=1`）。

### 8. 访客网络与控制台（运维要点）

- 访客网络：Android 策略路由 `31000: fwmark 0x0/0xffff iif lo lookup wlan0` 会抢走回包，
  需 `ip rule add to 192.168.77.0/24 lookup main priority 30000`；
- `console-in` 由 fki 按加载时文件大小记录偏移顺序读取，**只能追加**；截断后需补大量换行
  把长度推过偏移，或重启访客。

## 验收数据摘要

- venus-compute（4M 元素）：9.68–12.49 ms（五轮，直接运行）
- render-bench（macOS Vulkan）：50k/100k/200k/400k 三角形 171/120/76/54 FPS
- vkmark（容器对照）：Score 2165
- CMA：CmaTotal ≈ 1096MB；15 分钟浸泡 0 泄漏
- 访客内存：6,387,924,992 字节（6GB 方案）

## 未解决 / 后续

- Venus reply-shmem 竞态（上游）；
- Anland 双桌面并存（第二个 daemon + App 第二窗口）；
- 剪贴板/相机/音频转发；
- 长时间高负载下的连续堆碎片化（已大幅缓解，未彻底消除）。
