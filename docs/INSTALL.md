# 构建、安装、升级和恢复

这是 yudi 的开发预览。当前可从源码构建基础盘和部分项目组件。完整启动包仍需匹配的 Android 内核、宿主运行时、Anland 消费端、显示桥和 macOS 访客库。公开仓库保留各层源码、版本和散列，并记录尚缺的构建衔接。

## 设备与构建机

| 项目 | 已验证或可计算的要求 |
|---|---|
| 平板 | 小米 Pad 6 Max 14，设备代号 `yudi`，型号 `2307BRPDCC`，骁龙 8+。实测为 1 TB 版，官网对应 16 GB RAM。其他 SKU 和其他平板尚未覆盖。 |
| 实测 Android | Android 16、Linux 5.10.272，启动参数 `mem=8G`、`fki.carve_mb=7424`。Android 报告总 RAM 约 7.54 GiB，空闲阶段可用约 2.11 GiB。7424 MiB 是 FKI 划出的区域，实际访客可用容量由启动配置决定。这里的读数是实测配置，最低 RAM 门槛仍待测试。 |
| 平板存储 | 当前访客盘逻辑大小 50.0 GB，约 46.6 GiB。还要给 Android、chroot 和组件留空间。另一份 50 GB 候选另需同等容量，实测冷压缩备份约 31.5 GB。备份可存电脑或外置存储。 |
| 构建机 | Linux 或 WSL2，Python 3.9+、bash、GNU coreutils、C 编译器、liblz4、gdisk、`dissect.hypervisor`，自动下载需要 ORAS。公开 Linux 守护进程还需要 AArch64 交叉编译器。 |
| 构建机存储 | 下载层约 29.93 GB，ASIF 约 35.06 GB，最终 raw 盘 50.0 GB。同一卷从空缓存起峰值约 115 GB，建议预留 130 GB。已缓存且缓存与输出同卷时另需约 86 GB。GitHub 标准托管 runner 的 14 GB 磁盘不足以组装完整基础盘。 |

[小米官方规格](https://www.mi.com/xiaomi-pad-6-max/specs) · [GitHub 托管 runner 规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)

检查本机条件：

```sh
adb shell getprop ro.product.device
adb shell uname -r
adb shell df -h /data
adb shell grep MemAvailable /proc/meminfo
```

## 自动获取并组装基础盘

对用户自行运行的私有构建，固定 Tart OCI 层按每层 SHA-256 下载并缓存，可从空缓存构建。离线重建可继续用同一份已校验缓存。

```sh
mkdir -p "$HOME/yudi-build"
python3 tools/build.py image --download \
  --inputs "$HOME/yudi-build/cache" \
  --output "$HOME/yudi-build/base-26B123"
```

输出是经过 GPT/APFS 结构校验的 `disk.raw`。项目镜像还需要把配套访客库和设备启动配方装入匹配的输出盘，组装索引见[源码清单](SOURCE-MANIFEST.md)。GitHub 的自动下载和组装工作流适用于带 `yudi-image` 标签的私有自托管 Linux runner，成品保存在构建机。公开 Actions 构建开放组件。

## 用户数据和备份

| 操作 | 对数据的影响 |
|---|---|
| 在电脑下载并构建 | 只写本机缓存和新建输出目录。已有输出会被拒绝。 |
| 解锁 Android bootloader | 应按会清空 Android 用户数据处理。先备份照片、文件、应用数据和认证恢复信息。 |
| Magisk 手动入口 | 在已经准备好的 yudi Android 上读取私有运行配置，调用已有启动器。它自身不刷分区。使用的是管理员指定的访客磁盘。 |
| 切换已验证的组件版本 | 为新版本建立单独目录，保留旧的启动配置与组件。版本切换和更换 macOS 基础盘是两种操作。 |
| 替换访客盘 | 新盘与原盘分别保存。使用空白或重新组装的盘启动时，原盘上的 macOS 用户文件仍需要原盘或备份才能访问。 |

先关停访客再做一致性的盘备份，保留 SHA-256、对应的 Android 内核和 chroot 版本，以及曾经成功启动的组件清单。已有 50 GB 测试盘不原地覆盖。恢复时把上一个已验证的组件配置和备份盘恢复到新的路径，先检查版本，再选择由它们启动。

[AOSP Bootloader 解锁行为](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking) · [Magisk 接入](MAGISK.md) · [已知缺陷](RELEASE-NOTES.md)
