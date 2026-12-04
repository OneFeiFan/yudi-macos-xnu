# xnulinux-gpu

在 [xnulinux](https://github.com/AFK-surf/xnulinux)（把 macOS 内核作为 Linux 可加载模块运行）之上，
为高通 Adreno 设备打通 **macOS GPU 加速**与**显示通道**：

- macOS 的 Metal 应用经由 `venus → Turnip` 直通宿主 Adreno GPU；
- macOS 画面可通过 **Anland** 显示在 Android 应用里，并获得触控板、键盘与多窗口体验。

> English: GPU acceleration and display bridging for [xnulinux](https://github.com/AFK-surf/xnulinux)
> on Qualcomm Adreno devices (Venus/Turnip passthrough, plus a macOS→Anland display bridge).

仓库还包含 macOS 27.2 系统盘的构建工具链（`macos27/`）：从公开 tart OCI 镜像的 66 层拼出 50 GB raw 盘，并完成 Preboot cryptex 展开与 Data 卷准备。

## 已验证环境

| | |
|---|---|
| 设备 | 小米平板 6 Max（yudi），SM8550，Adreno 725，16 GB |
| 宿主 | Android 12 用户态 + 自编 GKI 5.10.272（`fki` 内建，`xnu.ko` 加载） |
| 访客 | macOS 27.2（Darwin 25.5.0, arm64, 4 vCPU, 6 GB RAM） |
| 结果 | 访客 Metal 走 Venus；`render-bench` 1280×800 @200k 三角形 75.7 FPS；vkmark（容器侧对照）Score 2165；macOS 可在 Anland 中实时显示并接受键鼠输入 |

## 架构

```
macOS 应用（Metal）
  → metal2vulkan（上游 xnulinux 的 xnu-cpu-metal）
  → Vulkan ICD：libvulkan_virtio（Mesa Venus 客户端 + IOKit libxnudrm）
  → XnuDrm kext → fki /dev/xnu-hostcall（misc 10:125）
  → 宿主 vgpu_daemon
  → virglrenderer 1.3.0（Venus 渲染器，WORKER_PROCESS）
  → Turnip（kgsl）→ Adreno GPU
```

macOS 帧缓冲另有第二条显示路径：`anland/mac-anland-bridge` 把访客 `fb.raw` 缩放拷入
Anland 消费者的 dmabuf，由 Anland App 呈现，并把触摸/键盘翻译回 XnuInput 的 evdev 记录。

## 目录

- `host/vgpu_daemon/` — 宿主渲染守护进程（连接 fki hostcall 与 virglrenderer）
- `host/virglrenderer/` — virglrenderer 1.3.0 的 Venus-on-xnudrm 补丁与构建脚本
- `host/boot/` — vendor_boot DTB 的 CMA 扩容、boot cmdline（`fki.carve_*`）补丁工具
- `tools/` — 设备与访客辅助脚本（控制台注入、网络、会话管理）
- `bench/` — macOS 侧 Vulkan 渲染基准 `render-bench` 与跑分方法
- `anland/` — macOS→Anland 显示桥（GPL-3.0）
- `macos27/` — macOS 27.2 系统盘构建工具链（tart OCI 66 层 → 50 GB raw）
- `docs/` — 架构、复现、跑分与运维记录

## 截图

![macOS 在 Anland 中实时显示（锁屏）](docs/images/anland-macos-lockscreen.png)

*macOS 画面经 `anland/mac-anland-bridge` 在 Anland App 中显示（2x 居中；HUD 提供触控板与键盘）。*

![Anland 中的 Plasma 桌面与 vkmark](docs/images/anland-plasma-vkmark.png)

*同一通道显示 Linux 桌面：KWin/Plasma（Anland 后端）与正在跑分的 vkmark。*

## 文档

- [架构](docs/ARCHITECTURE.md)
- [复现步骤](docs/SETUP.md)
- [跑分方法与结果](docs/BENCHMARKS.md)
- [Anland 桥](docs/ANLAND.md)
- [GPU 技术记录（脱敏）](docs/GPU-PLAN.md)
- [macOS 27 系统盘构建](macos27/README.md)（[RUNBOOK](macos27/docs/RUNBOOK.md)）
- [开源资产清单](docs/ASSETS.md)

## 许可

本仓库按目录分模块授权，每个源文件带 `SPDX-License-Identifier`；全文在 `LICENSES/`：

| 目录 | 许可 |
|---|---|
| `host/`（派生自 Linux 内核接口的部分） | GPL-2.0-only |
| `anland/`（链接 Anland 的 GPL-3.0 库） | GPL-3.0 |
| `tools/`、`bench/`、`docs/`、`macos27/` 及其他自有脚本 | MIT |

详见 [LICENSE](LICENSE) 与 [docs/ASSETS.md](docs/ASSETS.md)。

## 不包含

Apple 内核缓存（`kc.bin`）与 Apple SDK、小米 `boot/vendor_boot` 镜像、Geekbench 安装包、
macOS 安装盘（含工具链下载的 tart 层与生成的 raw 镜像）、第三方预编译产物（Mesa 发行包、Anland APK、kwin/xwayland deb 等）。
macOS 系统盘可由 `macos27/` 从公开 tart 镜像生成；其余物件的获取方式见 `docs/SETUP.md`（整理中）。

## 上游与致谢

- [xnulinux](https://github.com/AFK-surf/xnulinux) — 宿主形态的 XNU（`fki`/`xnu.ko`）与 GPU 基础
- [xnuDroid](https://github.com/Dere3046/xnuDroid) — 早期 GPU 工作与构建树
- [virglrenderer](https://gitlab.freedesktop.org/virgl/virglrenderer)、[Mesa](https://mesa3d.org)（Venus/Turnip）
- [Anland](https://github.com/superturtlee/anland) — Wayland 显示通道
- [lfdevs/mesa-for-android-container](https://github.com/lfdevs/mesa-for-android-container) 与
  [Droidspaces](https://github.com/Goldzxcbug/Droidspaces-rootfs-Desktop-builder) — Android 容器 GPU 用户态

## 免责声明

仅供个人设备上的研究与学习。macOS 及其组件受 Apple 许可约束；本仓库不提供任何 Apple 二进制。
