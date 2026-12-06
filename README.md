# Yudi macOS 开发预览

这是面向 yudi 的实验性 macOS 运行项目，仍处于实机点亮和验证阶段。当前基线成功启动桌面、运行 Safari 压力并完成 4K 视频和锁屏解锁组合。长时间稳定性、锁屏闪动、视频页组拒绝和冷启动抢占超时仍待解决。

12 月 6 日组合压力测试对应的宿主、访客和显示桥源码见[实机图形源码清单](docs/VERIFIED-GRAPHICS-20261206.md)。

## 构建

[下载镜像并生成基础盘](docs/BUILD-IMAGE.md) · [平板安装](docs/INSTALL.md) · [yudi FKI 内核](docs/KERNEL.md) · [源码目录](source/README.md) · [上游与致谢](docs/UPSTREAMS.md)

- GitHub Actions 的 **Build public components** 在 Linux 上交叉编译 Arm64 Anland 守护进程，生成 Magisk 手动启动模块。它们是本仓当前可从源码构建的产物。Anland Android App 有单独的源码构建流程。设备内核、宿主渲染器、显示桥和访客渲染库的完整干净构建仍在整理。
- 在 Linux 或 WSL2 上手动运行镜像脚本，它会从公开的 Tart OCI 来源下载并校验锁定的层。`--inputs` 是本机缓存目录。出厂 Android 还需要安装与固件匹配的 yudi FKI 内核，并为基础盘配好启动包和访客组件。
- 已部署基线与可重建组件的区别见 `manifests/baseline.json` 和[发布说明](docs/RELEASE-NOTES.md)、[源码清单](docs/SOURCE-MANIFEST.md)、[验证记录](docs/VALIDATION.md)。通过镜像布局验证的基础盘还需要设备配方及访客组件才能成为本项目的可启动盘。

```sh
python3 tools/build.py verify
python3 tools/build.py components --output out
mkdir -p "$HOME/yudi-build"
python3 tools/build.py image --download \
  --inputs "$HOME/yudi-build/cache" \
  --output "$HOME/yudi-build/base-26B123"
```

组件构建需要 Python、POSIX shell 和 `aarch64-linux-gnu-gcc`。首次下载与装配建议在电脑上预留 130 GB。 [基础盘教程与依赖](docs/BUILD-IMAGE.md)

## Magisk 手动启动

模块卡片显示独立的版本号。为 yudi 准备好运行时后，点模块的「操作」按钮启动。模块只在手动点击时运行。它验证私有配置中选定的启动脚本和校验值，然后把启动交给现有运行时。详情见 [Magisk 接入](docs/MAGISK.md)。

## 更新与恢复

每个候选单独保存。升级前保留上一版启动器及组件、已验证的离线冷备份和独立的用户盘。先用下面的命令比对设备、基础系统构建号、运行时约定和组件摘要。清单里仍待核验的组件会明确阻止生成可应用的计划。

```sh
python3 tools/build.py update-plan --installed /private/installed-version.json
```

本预览已有比对工具。组件事务安装、冷恢复实机演练以及从干净环境重建完整运行栈仍待完成。参考实现分别管理基础盘、项目组件和版本更新。 [一加平板构建说明](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/main/docs/BUILD.md) · [一加平板安装、升级与恢复](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/main/docs/INSTALL.md)

## 发布范围

这个仓库保存可再分发源码、构建配方、组件版本和校验值。macOS 基础盘由电脑上的脚本从固定公开来源装配。生成的磁盘、苹果工具链、厂商原件、本机配置和凭据保存在用户自己的构建或备份目录。Anland 源码的许可证见 [GPLv3](vendor/anland/LICENSE)。镜像组装脚本授权和来源见 [NOTICE](vendor/macos27/NOTICE)。
