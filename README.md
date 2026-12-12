# Yudi macOS 开发预览

## 小米 Pad 6 Max 14 上的 macOS 27.2

[安装指南](docs/INSTALL.md) · [下载 Actions 安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) · [原地升级](docs/UPGRADE.md) · [实测数据](docs/DEVICE-20261212.md#独立工作盘组合压力测试)

2026 年 12 月 12 日，测试平板使用已安装的 Android FKI 内核（`Image` 摘要前缀 `958a83d6`）和冷备份恢复的工作盘，完成 Safari、多窗口、4K 视频和锁屏解锁测试。采集到的 2,532 个呈现帧均使用共享单拷贝。锁屏、解锁和关闭 Finder 时各有一次 Core Animation 等待超时，随后画面继续更新。

> **首次安装先核对 Android 内核。** [下载 FKI 预发布 pre.2](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2)。该版内核 `46dc5ca9` 已通过离线接口检查，尚未实机启动。已有兼容内核的设备可以继续使用原版。下面的截图来自实机版 `958a83d6`。[比较两个版本并检查安装条件](docs/KERNEL.md#如何选择内核)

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

准备一台小米 Pad 6 Max 14（`yudi`）、一台 x86_64 Linux 或 Windows + WSL2 电脑和一根 USB 数据线。实测设备为 16 GB 内存、1 TB 存储、Android 16。其他配置仍待验证。

| 你现在的情况 | 下一步 |
| --- | --- |
| 平板仍在用原厂内核 | 先看[设备与备份要求](docs/INSTALL.md)和[配套内核](docs/KERNEL.md)。找不到匹配的发布件时，先不用下载系统盘 |
| 已有兼容内核和 macOS 27.2（26B123）冷备份 | 从 [Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 选择 `main` 上成功的构建，下载 `yudi-install-kit`，按[自动安装步骤](docs/DEVICE-KIT.md#自动安装入口)恢复工作盘 |
| 已有兼容内核，需要从零制作系统盘 | 在电脑上预留约 130 GB，按[制盘说明](docs/BUILD-IMAGE.md)下载并转换 Tart 镜像。新制盘的首次桌面仍待实机验收 |
| 已启动，想确认桌面可用 | 参考 [Finder 实机图与登录说明](docs/INSTALL.md#首次登录和解锁)，打开一个窗口再关闭，确认桌面会重绘 |
| 平板已有能运行的工作盘 | 按[原地升级与回退](docs/UPGRADE.md)更新组件。仅更新启动器或网络时也可[复用已传的盘](docs/DEVICE-KIT.md#更新启动器或联网组件沿用已传的工作盘) |
| 需要手动安装个别组件 | [Anland](docs/INSTALL.md#3-安装-anland-并接入-magisk) · [启动模块](docs/MAGISK.md) · [访客图形插件](docs/INSTALL-GUEST-BUNDLE.md) · [平板端更新](docs/INSTALL-ON-DEVICE.md) |

安装包提供运行组件和安装工具。Android 启动镜像由[独立内核项目](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)提供。系统盘需另行准备。首次执行 `python3 -B yudi.py inputs` 时，电脑会按需取得约 23.6 MB 的原厂文件，生成访客 KC、缓存和清单。已有匹配输入时可离线复用。

自行编译可参考[运行组件构建指南](docs/BUILD-RUNTIME.md)。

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

[12 月 12 日的组合测试](docs/DEVICE-20261212.md#独立工作盘组合压力测试)未观察到缓冲池拒绝或 GPU 挂起，采样无法排除瞬时闪烁。较早的 12 月 6 日测试记录了 3,004 个共享单拷贝呈现帧、47 次视频页组分配拒绝和 1 次合成栅栏超时。这轮记录来自已配好的运行环境。长期稳定性和冷启动仍需跟踪。升级前请保留工作盘和配套启动包。[已知问题](docs/RELEASE-NOTES.md) · [组件校验值](manifests/verified-graphics-20261206.json) · [升级与恢复](docs/INSTALL.md#升级与恢复)

在 [KernelSU 或 Magisk](docs/MAGISK.md) 的模块卡片上点击「操作」可以启动已选工作盘。支持 WebUI 的 KernelSU 管理器还可检查 GitHub Releases。下载和安装更新仍需电脑。

仓库发布源码和构建配方。macOS 磁盘、SDK、厂商文件和个人配置由构建者在本地准备。[源码目录](source/README.md) · [上游与致谢](docs/UPSTREAMS.md) · [镜像工具来源](vendor/macos27/NOTICE)
