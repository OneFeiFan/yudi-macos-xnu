# 上游、依赖与致谢

2026 年 12 月 12 日的 [上游移植清单](UPSTREAM-PORTS.md) 逐项列出了三个参考项目的版本、实际采用的代码、平台差异和验收范围。

以下列出已核对的 14 个来源或项目。一个条目可能覆盖同一生态里的多个工具。各文件保留自己的许可证，匹配的提交、源码和运行构建对应关系见 [源码清单](SOURCE-MANIFEST.md)。

| 项目 | 在 yudi 中的作用 |
|---|---|
| [AFK-surf/xnulinux](https://github.com/AFK-surf/xnulinux) | XNU 作为 Linux 模块和宿主设备接口的直接参考上游。 |
| [xnuDroid](https://github.com/Dere3046/xnuDroid) | 本地 XNU 工作树已有的远端来源，公开源码快照保留本地驱动与适配修改。 |
| [Apple XNU](https://github.com/apple-oss-distributions/xnu) | 开放的 XNU 内核源代码。Apple 的 macOS 系统文件由构建器从已锁定的基础来源取得。 |
| [UniXNU](https://github.com/UniXNU) | 上游移植的 4 KiB 页 XNU 参考。 |
| [macOS-DroidVM](https://github.com/Droid-VM/macOS-DroidVM) | 部分访客 kext 的来源及 Linux/Android 宿主架构参考。 |
| [Mesa](https://mesa3d.org/) | Turnip、Venus 等图形层的代码基础，图形常量和描述符私有化是本项目叠加的改动。 |
| [virglrenderer](https://gitlab.freedesktop.org/virgl/virglrenderer) | 宿主 GPU 命令渲染代码基础。 |
| [Metal2Vulkan](https://github.com/steelbrain/metal2vulkan) | 访客 Metal 到 Vulkan 的实现基础。 |
| [Anland](https://github.com/SuperTurtleDev/anland) | Android 展示、守护进程、生产者和协议接口基础。包含本地 consumer fence 与 Magisk 策略改动。 |
| [Android GKI](https://source.android.com/docs/core/architecture/kernel/generic-kernel-image) 与 [yudi 内核分支](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max) | Android 内核基础和设备适配。实机模块的完整构建映射仍在补齐。 |
| [Droidspaces GKI 编排](https://github.com/404-GCross/Droidspaces_GKI_Buildin_Local) | 内核构建环境编排来源。 |
| [Tart macOS 模板](https://github.com/cirruslabs/macos-image-templates) | macOS 27.2 固定 OCI 层的来源。 |
| [Magisk](https://github.com/topjohnwu/Magisk) | Android 模块与手动启动入口。 |
| [一加平板 2 Pro macOS](https://github.com/yzddmr6/onepluspad-2pro-macos) | 移植 Darwin 26 的文件描述符、卷查找和 nullfs 补丁。构建、更新和故障恢复也借鉴了项目的组织方式。 |

镜像工具还使用 [ORAS](https://oras.land/)、[Dissect Hypervisor](https://github.com/fox-it/dissect.hypervisor) 和 [LZ4](https://github.com/lz4/lz4)。这些构建工具另计。更多传递依赖以各上游自己的锁文件和许可证为准。
