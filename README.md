# Yudi macOS 开发预览

在小米 Pad 6 Max 14（`yudi`）上运行 macOS 27.2。已配置好的实机曾完成 Safari、多窗口、4K 视频和锁屏解锁组合测试。宿主图形守护进程已从公开源码重建并在平板启动。12 月 7 日使用 GitHub 构建的宿主和访客图形包部署到恢复工作盘，启动到了 loginwindow。WindowServer 拒载插件，首故障已定位为临时启动探针覆盖通用启动器的默认参数，漏传自编 XNU 开发补丁所需的 `amfi_get_out_of_my_way=1`。12 月 8 日修复 arm64e Rust 运行时的指针认证（返回地址、间接调用和函数指针签名）后，重建的访客包在工作盘上完成桌面启动验收：WindowServer 稳定运行，显示桥以共享单拷贝路径持续呈现帧，并抓到可见桌面截图。开始安装前，请确认工作盘、启动包与访客图形组件相互配套。[实机验证记录](docs/VERIFIED-GRAPHICS-20261206.md) · [干净构建记录](docs/BUILD-RUNTIME.md)

本轮从公开源码运行了 GitHub Actions，构建结果、实际下载产物与仍需配套的安装环节见[复现记录](docs/REPRODUCIBILITY.md)。

## 从哪里开始

| 你的起点 | 接下来做什么 |
| --- | --- |
| 首次在自己的平板上安装 | [核对设备、空间、解锁和槽位要求](docs/INSTALL.md)，然后准备[配套内核和 boot 镜像](docs/KERNEL.md) |
| 已有 macOS 冷备份和校验文件 | [从本地备份恢复独立工作盘](docs/INSTALL.md#从已有冷备份恢复工作盘)，跳过 Tart 下载 |
| 需要生成基础盘 | [在 Linux 或 WSL2 上下载镜像并装配](docs/BUILD-IMAGE.md)，预留约 130 GB |
| 想从源码编译工具 | [准备工具链并分组件编译](docs/BUILD-RUNTIME.md) |
| 已有完整设备运行包 | [安装 Anland](docs/INSTALL.md#3-安装-anland-并接入-magisk)，[安装访客图形 bundle](docs/INSTALL-GUEST-BUNDLE.md)，再[配置 Magisk 手动启动](docs/MAGISK.md) |
| 只想在平板上更新访客包（不用电脑） | 在平板上下载 Release 或 Actions 产物，按[在平板上安装访客图形 bundle](docs/INSTALL-ON-DEVICE.md) 完成事务安装并启动桌面 |

## 可以从源码构建什么

| 组件 | 本次结果 |
| --- | --- |
| Anland 守护进程、Magisk 启动模块 | WSL2 本地构建成功 |
| Anland Android APK | GitHub Actions 构建成功，产物需要签名 |
| DMA16、scanout、XNU 宿主模块 | 三个 `.ko` 构建成功，前两个已在临时启动的 FKI 内核上加载 |
| ARM64 Linux 宿主显示组件 | 显示桥、producer 库、KGSL 渲染库和图形守护进程编译成功 |
| macOS 访客 Metal 插件 | WindowServer 候选只构建 arm64e。已补齐 yudi Turnip 传输源码及其 XnuDrm 客户端。[构建范围与架构检查](docs/BUILD-RUNTIME.md#macos-访客的-metal-插件) |
| 访客启动包 | 工作盘需要配套 KC、trust cache 和访客组件。2026-12-08 修复 arm64e 指针认证后，GitHub 重建的访客包完成最小桌面启动验收：显示桥共享单拷贝持续呈现，WindowServer 无新崩溃 |

在 Linux 或 WSL2 的仓库根目录执行以下命令，会生成 `out/anland-daemon-linux-arm64.tar.gz` 和 `out/yudi-macos-magisk.zip`。需要 Python 3、POSIX shell 和 `aarch64-linux-gnu-gcc`。

```sh
python3 tools/build.py components --output out
```

## 版本与已知问题

12 月 6 日的实机组合测试记录了 3,004 个共享单拷贝呈现帧、47 次视频页组分配拒绝和 1 次合成栅栏超时。这轮记录来自已配好的运行环境。长期稳定性和冷启动仍需跟踪。升级前请保留工作盘和配套启动包。[已知问题](docs/RELEASE-NOTES.md) · [组件校验值](manifests/verified-graphics-20261206.json) · [升级与恢复](docs/INSTALL.md#升级与恢复)

Magisk 模块卡显示启动器版本，准备好配套运行包后，点「操作」可手动启动。升级已有配置时，可用 `python3 tools/build.py update-plan --installed /path/to/installed-version.json` 比对版本和摘要。[更新与恢复步骤](docs/INSTALL.md#升级与恢复) · [Magisk 接入](docs/MAGISK.md)

仓库发布源码和构建配方。macOS 磁盘、SDK、厂商文件和个人配置由构建者在本地准备。[源码目录](source/README.md) · [上游与致谢](docs/UPSTREAMS.md) · [镜像工具来源](vendor/macos27/NOTICE)
