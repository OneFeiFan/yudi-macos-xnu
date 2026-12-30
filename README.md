# Yudi macOS

小米 Pad 6 Max 14（yudi）的 macOS 26B123 实验环境。当前主线使用 OrangeFox、YudiGpu、TurnipMetal、macOS 原生 Wi‑Fi 和 NFS。

**原生显卡已在平板上驱动 macOS 桌面。** [独立启动试验包](tools/gpu-native/launch/README.md)已完成 Safari 多窗口负载和 4K Main10 前台播放。锁屏、唤醒、解锁和解锁后的组合负载仍待验证。内核集合、两个宿主模块、显卡服务、触控板显示端、显示桥、Wi‑Fi、共享网络、蓝牙和维护工具按同一份清单核对。不要把离线目录装入平板的 releases，也不要把历史记录当作安装说明。

## 开始

- [当前架构、组件状态与增量检查](docs/CURRENT.md)说明哪些入口仍在用、旧依赖何时能移除，以及同步前需要查什么。

- [核对橙狐、FKI 与运行包](docs/KERNEL.md)列出三仓版本、源码检查和实物校验命令。
- [构建和验收](docs/REC-AI-GUIDE.md)列出输入、命令与未完成项。
- [原生显卡](tools/gpu-native/README.md)、[Wi‑Fi](docs/REC-WIFI-NATIVE.md)、[共享文件夹](docs/REC-SHARE.md)、[触控板](docs/REC-TRACKPAD.md)、[蓝牙](docs/REC-BLUETOOTH.md)与[维护工具](docs/REC-TOOLS.md)分别说明机制及诊断方法。
- [组件摘要](manifests/native-components.json)约束离线成品。[源码清单](manifests/source-inputs.json)与 [导出检查器](tools/export-source.py)约束源码交付。Apple SDK、原厂固件、配套内核输入、磁盘镜像和用户资料需要单独保管。

[独立数据装配](tools/reproduce/host/README.md#独立装配-rec-数据)已从源码和固定上游输入复现全部 55 项共享文件。原生组件还缺独立构建的 `kc.bin`。[原启动包打包器](tools/gpu-native/launch/package.py)仍依赖固定的 REC 归档。原生路径使用 YudiGpu 和 NFS，不接受旧图形服务、XnuCpuMetal 或 XnuDrm。

## 本地检查

```sh
python3 -IB tests/test_rec_native_receipt.py
python3 -IB tests/test_gpu_native_kit.py
(cd tools/boot-menu/rec-tools/host && go test -run '^TestDerive' .)
```

这些检查不操作设备。对安装、卸载、访客磁盘、热点连接和显卡实机表现的判断需要各自的现场证据。
