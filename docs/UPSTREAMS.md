# 上游、依赖与致谢

## 三个主要参考项目

| 项目 | yudi 采用的内容 |
| --- | --- |
| [AFK-surf/xnulinux](https://github.com/AFK-surf/xnulinux) | 在 Linux 上托管 XNU 的基础架构，以及内存、输入、磁盘、GPU 和 [USB](REC-USB.md) 桥接接口 |
| [Dere3046/xnuDroid](https://github.com/Dere3046/xnuDroid) | Android 物理内存映射、用户栈和访客退出等兼容补丁 |
| [一加平板 2 Pro macOS](https://github.com/yzddmr6/onepluspad-2pro-macos) | Darwin 26 文件描述符、卷查找和 nullfs 补丁，构建、升级和恢复流程的组织方式，以及让 `bluetoothd` 使用标准控制器的[五个文件](../source/xnulinux/kexts/XnuBluetooth/UPSTREAM)，原作者另有 lenzhang 与 breezeczz |

键盘盖触控板以苹果设备呈现的部分来自 [xiaomi-pad6max-macos](https://github.com/a414339491-source/xiaomi-pad6max-macos)，[出处](../source/xnulinux/kexts/XnuInput/trackpad/UPSTREAM)另记。

[移植清单](UPSTREAM-PORTS.md)列出了对照的提交、采用范围和平台差异。感谢以上项目及下列依赖的维护者。

## 其他源码和工具

| 项目 | 用途 |
| --- | --- |
| [Apple XNU](https://github.com/apple-oss-distributions/xnu) | 开放的 XNU 内核源代码。Apple 的 macOS 系统文件由构建器从已锁定的基础来源取得。 |
| [UniXNU](https://github.com/UniXNU) | 上游移植的 4 KiB 页 XNU 参考。 |
| [macOS-DroidVM](https://github.com/Droid-VM/macOS-DroidVM) | 部分访客 kext 的来源及 Linux/Android 宿主架构参考。 |
| [Mesa](https://mesa3d.org/) | Turnip、Venus 等图形层的代码基础，图形常量和描述符私有化是本项目叠加的改动。 |
| [virglrenderer](https://gitlab.freedesktop.org/virgl/virglrenderer) | 宿主 GPU 命令渲染代码基础。 |
| [Metal2Vulkan](https://github.com/steelbrain/metal2vulkan) | 访客 Metal 到 Vulkan 的实现基础。 |
| [Anland](https://github.com/SuperTurtleDev/anland) | Android 展示、守护进程、生产者和协议接口基础。包含本地 consumer fence 与 Magisk 策略改动。 |
| [Android GKI](https://source.android.com/docs/core/architecture/kernel/generic-kernel-image) 与 [yudi 内核分支](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max) | Android 内核基础、FKI 设备适配和[独立启动镜像](KERNEL.md)。 |
| [Droidspaces GKI 编排](https://github.com/404-GCross/Droidspaces_GKI_Buildin_Local) | 内核构建环境编排来源。 |
| [Tart macOS 模板](https://github.com/cirruslabs/macos-image-templates) | macOS 27.2 固定 OCI 层的来源。 |
| [Magisk](https://github.com/topjohnwu/Magisk) 和 [KernelSU](https://github.com/tiann/KernelSU) | Android 模块与手动启动入口。KernelSU 还提供 WebUI。 |
| [ORAS](https://oras.land/)、[Dissect Hypervisor](https://github.com/fox-it/dissect.hypervisor) 和 [LZ4](https://github.com/lz4/lz4) | 下载和转换 Tart 镜像层。 |
| [LZFSE](https://github.com/lzfse/lzfse) | 在电脑上解压配套的原厂内核集合。 |

各项目保留原有许可证和版权声明。版本与来源见[源码清单](SOURCE-MANIFEST.md)和[镜像工具声明](../vendor/macos27/NOTICE)。传递依赖以各上游的锁文件与许可证为准。
