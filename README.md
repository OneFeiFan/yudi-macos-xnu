# Yudi macOS

在小米 Pad 6 Max 14（`yudi`）上运行 macOS 27.2。Android 的 Linux 内核托管 XNU，Anland 显示 macOS 桌面并接收触控输入。可通过 KernelSU 或 Magisk 模块手动启动。

[安装指南](docs/INSTALL.md) · [下载 Actions 安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) · [日常启动](docs/MAGISK.md) · [原地升级](docs/UPGRADE.md) · [实测与复现](docs/REPRODUCIBLE-RESULTS.md) · [报告问题](CONTRIBUTING.md)

**橙狐独立启动实验**　[方案与构建](docs/DUAL-BOOT-STUDY.md) · [复现记录](docs/REPRODUCIBLE-RESULTS.md) · [当前配套与已知问题](docs/REC-WIFI-CONNECTION.md)。已实机进入桌面。macOS 自带 Wi-Fi 能扫描，连接和换网尚未通过。下方日常安装指南仍面向 Android 桌面启动方式。

> [!WARNING]
> **开发预览，仅适用于 yudi。** 需要 root 和专用 Android 内核。解锁引导加载程序会清除用户数据，请先备份。实机已从冷备份进入桌面，全新系统盘的首次启动仍待验证。

## 小米 Pad 6 Max 14 上的 macOS 27.2

[![解锁后回到 macOS 桌面，屏幕两侧为 Anland 触控按键](docs/images/yudi-20261212/desktop.png)](docs/images/yudi-20261212/desktop.png)

| Safari 运行 WebGL，后方为 Finder 窗口 | Safari 运行期间播放 4K HEVC Main 10 视频 |
|:--:|:--:|
| [![Safari 运行 WebGL，后方为 Finder 窗口](docs/images/yudi-20261212/safari-finder.png)](docs/images/yudi-20261212/safari-finder.png) | [![Safari 运行期间播放 4K HEVC Main 10 视频](docs/images/yudi-20261212/video-4k.png)](docs/images/yudi-20261212/video-4k.png) |

画面来自平板的 2880 × 1800 原始截屏，左右两侧为 Anland 触控按键。点击图片可查看原图。视频片段来自 [NASA Johnson · 国际空间站地球观测](https://svs.gsfc.nasa.gov/30771/)。

## 如何开始

实测设备为 Android 16、16 GB 内存、1 TB 存储。其他配置尚未验证。安装需要一台 x86_64 Linux 或 Windows + WSL2 电脑和 USB 数据线。

| 当前情况 | 下一步 |
| --- | --- |
| 第一次安装 | 先[检查机型、内核与空间](docs/INSTALL.md)。确认内核兼容后再下载系统盘 |
| 有 macOS 27.2（26B123）冷备份 | 下载 `yudi-install-kit`，[从备份创建工作盘](docs/INSTALL.md#从已有冷备份恢复工作盘)，无需重下镜像 |
| 没有系统盘 | 在电脑上[下载并转换 Tart 镜像](docs/BUILD-IMAGE.md)，建议预留 130 GB |
| 平板上已有可用桌面 | [配置启动按钮](docs/MAGISK.md)或[升级运行组件](docs/UPGRADE.md)，无需重传整盘 |

Actions 安装包提供运行组件和安装工具。macOS 系统盘需在本地准备，Android 启动镜像由[独立内核仓库](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)发布。

## 实测与限制

- **桌面与图形**　[12 月 13 日源码实测](docs/DEVICE-20261213-COMPLETION.md)完成 Safari WebGL、多窗口缩放、两段 4K Main10 和动态锁屏解锁。显示桥采集的 2,578 个新帧全部为共享单拷贝。测试使用本地构建，现有安装包的组件版本见 [固定清单](.github/kit-inputs.json)。
- **稳定性**　首次启动因插件权限异常中断，原地修正后恢复。此前的[合成等待超时](docs/DEVICE-20261212.md#独立工作盘组合压力测试)在本轮未复现。瞬时闪烁、帧率波动和内存回收仍需跟踪。
- **内核**　截图和测试使用已安装的 `958a83d6`。预发布版 `pre.2`（`46dc5ca9`）通过离线检查，尚未在平板上启动。[内核对照表](docs/KERNEL.md#如何选择内核) · [首次启动记录](docs/CI-20261212.md#独立盘首次启动)
- **OpenGL 实验**　[glmark2 窗口版已连续运行 33 项](docs/GLMARK2-20261220.md)。第 21 项出现软件回退，部分运动画面有偶发细线。

## 开发与贡献

[源码目录](source/README.md) · [构建运行组件](docs/BUILD-RUNTIME.md) · [上游移植清单](docs/UPSTREAM-PORTS.md) · [复现记录](docs/REPRODUCIBILITY.md) · [贡献指南](CONTRIBUTING.md)

本项目的原创代码采用 [MIT 许可证](LICENSE)。引入的源码和工具沿用各自的许可证。参见[上游与致谢](docs/UPSTREAMS.md)、[源码清单](docs/SOURCE-MANIFEST.md)和[镜像工具声明](vendor/macos27/NOTICE)。
