# Yudi macOS 开发预览

## 小米 Pad 6 Max 14 上的 macOS 27.2

2026 年 12 月 12 日，使用冷备份恢复的工作盘完成了 Safari、多窗口、4K 视频与锁屏解锁组合测试。采集到的 2,532 个呈现帧均使用共享单拷贝。**锁屏、解锁和关闭 Finder 时各有一次 Core Animation 等待超时**，随后画面继续更新。[查看实测数据与限制](docs/DEVICE-20261212.md#独立工作盘组合压力测试) · [安装说明](docs/DEVICE-KIT.md) · [已安装设备升级](docs/UPGRADE.md)

[![解锁后回到 macOS 桌面，屏幕两侧为 Anland 触控按键](docs/images/yudi-20261212/desktop.png)](docs/images/yudi-20261212/desktop.png)

| Safari 运行 WebGL，后方为 Finder 窗口 | Safari 运行期间播放 4K HEVC Main 10 视频 |
|:--:|:--:|
| [![Safari 运行 WebGL，后方为 Finder 窗口](docs/images/yudi-20261212/safari-finder.png)](docs/images/yudi-20261212/safari-finder.png) | [![Safari 运行期间播放 4K HEVC Main 10 视频](docs/images/yudi-20261212/video-4k.png)](docs/images/yudi-20261212/video-4k.png) |

画面来自平板的 2880 × 1800 原始截屏，左右两侧为 Anland 触控按键。点击图片可查看原图。视频片段来自 [NASA Johnson · 国际空间站地球观测](https://svs.gsfc.nasa.gov/30771/)。

<details>
<summary>早期启动验收、上游移植与已知限制</summary>

> **2026-12-12 · 独立工作盘已进入可交互桌面。** 从 50 GB 本地冷备份恢复，使用 [实机对应的 Actions 安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48967619259) 和匹配的设备输入，确认 Finder 窗口关闭后桌面重绘，206 个呈现帧全部为共享单拷贝。本次沿用已安装的兼容 Android 内核和 Anland 客户端。详见[复现记录与限制](docs/CI-20261212.md#独立盘首次启动)。

在小米 Pad 6 Max 14（`yudi`）上运行 macOS 27.2。这个分支是开发预览版。2026 年 12 月 12 日，上游移植候选在恢复工作盘进入了桌面，完成四段散页映射、Safari、多窗口、4K 视频和动态锁屏组合验收。随后调整了视频分配顺序，单独验证了 4K、动态锁屏、唤醒和解锁。

建议先看[本次实机结果与限制](docs/DEVICE-20261212.md)、[三个上游的移植清单](docs/UPSTREAM-PORTS.md)和[构建复现记录](docs/REPRODUCIBILITY.md)。组合测试使用本地网页。另在独立工作盘实测了可选网络，访客通过 DHCP 获取地址，使用 DNS 解析并完成外部 HTTPS 请求。当前版本仍有帧率和内存回收方面的限制。

[本轮云端构建、二进制差异和实机安装记录](docs/CI-20261212.md)

</details>

## 从哪里开始

**已有安装包，想更新运行组件**　[原地升级与回退](docs/UPGRADE.md)支持沿用工作盘、增量传输、试启动后确认。新版 KernelSU 模块可以在 WebUI 手动检查 GitHub Releases。macOS 系统版本与 Android 启动分区保持不变。

**只需更换启动器或网络**　[复用已传的工作盘](docs/DEVICE-KIT.md#更新启动器或联网组件沿用已传的工作盘)时，只要访客图形载荷和配套固件相同，就可直接更新启动器和联网组件，无需再传系统盘。

**首次安装**　准备 macOS 27.2（26B123）系统盘和[配套 Android 内核](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)。在新版安装包目录运行 `python3 -B yudi.py inputs` 即可自动准备访客 KC、完整缓存和清单。首次只下载约 23.6 MB 原厂成员，不需要从旧设备导出配套文件。也可直接使用[自动安装入口](docs/DEVICE-KIT.md#自动安装入口)，由安装器按需准备。新生成的配套文件还需单独验证首次启动。

**优先[下载 GitHub Actions 安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml)**。选择成功的构建，下载页面底部的 `yudi-install-kit`，按[免编译安装说明](docs/DEVICE-KIT.md)准备本机输入。有冷备份可以完全跳过系统镜像下载。安装包不包含系统盘、Android boot、设备签名密钥或访客的私人固件。云端构建通过和整机首次安装通过分别记录。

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
| DMA16、scanout、XNU 宿主模块 | 三个模块均在 Android 5.10.272 上加载并配套运行。更新内核前仍要核对 KMI |
| ARM64 Linux 宿主显示组件 | 显示桥、producer 库、KGSL 渲染库和图形守护进程编译成功 |
| macOS 访客 Metal 插件 | WindowServer 候选只构建 arm64e。已补齐 yudi Turnip 传输源码及其 XnuDrm 客户端。[构建范围与架构检查](docs/BUILD-RUNTIME.md#macos-访客的-metal-插件) |
| 访客启动包 | 工作盘需要匹配的 KC、平台构建清单和访客组件。[本次配套步骤](docs/DEVICE-20261212.md)使用带八个驱动的 k27 KC |

在 Linux 或 WSL2 的仓库根目录执行以下命令，会生成 `out/anland-daemon-linux-arm64.tar.gz` 和 `out/yudi-macos-magisk.zip`。需要 Python 3、POSIX shell 和 `aarch64-linux-gnu-gcc`。

```sh
python3 tools/build.py components --output out
```

## 版本与已知问题

12 月 6 日的实机组合测试记录了 3,004 个共享单拷贝呈现帧、47 次视频页组分配拒绝和 1 次合成栅栏超时。这轮记录来自已配好的运行环境。长期稳定性和冷启动仍需跟踪。升级前请保留工作盘和配套启动包。[已知问题](docs/RELEASE-NOTES.md) · [组件校验值](manifests/verified-graphics-20261206.json) · [升级与恢复](docs/INSTALL.md#升级与恢复)

模块卡片显示启动器版本，点「操作」可手动启动。已安装的工作盘优先按[增量更新流程](docs/UPGRADE.md)操作。[更新与恢复步骤](docs/INSTALL.md#升级与恢复) · [Magisk 接入](docs/MAGISK.md)

仓库发布源码和构建配方。macOS 磁盘、SDK、厂商文件和个人配置由构建者在本地准备。[源码目录](source/README.md) · [上游与致谢](docs/UPSTREAMS.md) · [镜像工具来源](vendor/macos27/NOTICE)
