# Yudi 集成工具

当前运行入口和验收记录见[原生 REC 桌面](../../tools/gpu-native/launch/README.md)。

- [diagnostics/](diagnostics/) 提供首故障采集、画面与日志关联、REC 控制台传输及访客 CPU 采样。各工具的运行环境以[实机验收记录](../../docs/DEVICE-20261212.md)和所选运行包为准。
- [macos27/](macos27/) 保留磁盘镜像工具与来源清单。
- [来源清单](docs/ASSETS.md) 保留原始目录与许可映射。早期 Android、Venus 实验按[历史索引](../../docs/REPRODUCIBLE-RESULTS.md#查旧版本)查阅。现用的 Anland 协议放在 [vendor/anland/common](../../vendor/anland/common/)。

## 许可

保留原项目的 [LICENSE](LICENSE)、[LICENSES](LICENSES/) 和[来源清单](docs/ASSETS.md)。具体许可见各文件的 SPDX 标识。

## 上游与致谢

- [xnulinux](https://github.com/AFK-surf/xnulinux) — 宿主形态的 XNU（`fki`/`xnu.ko`）与 GPU 基础
- [xnuDroid](https://github.com/Dere3046/xnuDroid) — 早期 GPU 工作与构建树
- [virglrenderer](https://gitlab.freedesktop.org/virgl/virglrenderer)、[Mesa](https://mesa3d.org)（Venus/Turnip）
- [Anland](https://github.com/superturtlee/anland) — Wayland 显示通道
- [lfdevs/mesa-for-android-container](https://github.com/lfdevs/mesa-for-android-container) 与
  [Droidspaces](https://github.com/Goldzxcbug/Droidspaces-rootfs-Desktop-builder) — Android 容器 GPU 用户态

## 免责声明

仅供个人设备上的研究与学习。macOS 及其组件受 Apple 许可约束；本仓库不提供任何 Apple 二进制。
