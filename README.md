# Yudi macOS

小米 Pad 6 Max 14（yudi）的 macOS 26B123 实验环境。当前主线使用 OrangeFox、YudiGpu、TurnipMetal、macOS 原生 Wi‑Fi 和 NFS。

**当前开发基线已在平板上从新盘冷启动进入 Finder。** 从[66 层基础盘](docs/BUILD-IMAGE.md)展开 Preboot，首次安装驱动后使用[桌面包](tools/gpu-native/launch/README.md#独立盘冷启动)。[实测索引](docs/REPRODUCIBLE-RESULTS.md)记录原生指针、Safari 多窗口、4K 播放和锁屏恢复的实机结果。

## 开始

- [当前架构、组件状态与增量检查](docs/CURRENT.md)说明哪些入口仍在用、旧依赖何时能移除，以及同步前需要查什么。
- [核对橙狐、FKI 与运行包](docs/KERNEL.md)列出三仓版本、源码检查和实物校验命令。
- [构建和验收](docs/REC-AI-GUIDE.md)列出输入、命令与未完成项。
- [批量测试手册](docs/DEVICE-TEST-PLAN.md)列出当前这批改动在电脑和平板上的操作、期望结果与判定方法。
- [原生显卡](tools/gpu-native/README.md)、[Wi‑Fi](docs/REC-WIFI-NATIVE.md)、[共享文件夹](docs/REC-SHARE.md)、[触控板](docs/REC-TRACKPAD.md)、[蓝牙](docs/REC-BLUETOOTH.md)与[维护工具](docs/REC-TOOLS.md)分别说明机制及诊断方法。
- [组件摘要](manifests/native-components.json)约束离线成品。[源码清单](manifests/source-inputs.json)与 [导出检查器](tools/export-source.py)约束源码交付。Apple SDK、原厂固件、配套内核输入、磁盘镜像和用户资料需要单独保管。

[新版启动包](tools/gpu-native/launch/README.md#离线复现)从本轮输出、固定的上游输入和工作盘身份组装。按开发清单核对 55 项共享文件和 19 项原生组件。启动探针和[信任缓存](tools/gpu-native/launch/README.md#独立生成信任缓存)均已独立生成，无需旧 REC 归档。原生图形使用 YudiGpu 和 TurnipMetal，KC 包含 NFS 客户端。正式配套的历史摘要只用于核对。

## 本地检查

```sh
python3 -IB tests/test_rec_native_receipt.py
python3 -IB tests/test_gpu_native_kit.py
(cd tools/boot-menu/rec-tools/host && go test -run '^TestDerive' .)
```

这些检查不操作设备。对安装、卸载、访客磁盘、热点连接和显卡实机表现的判断需要各自的现场证据。
