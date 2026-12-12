# 在小米 Pad 6 Max 上安装与启动

**当前候选的首选入口**是 [GitHub Actions 安装包](DEVICE-KIT.md)。先阅读本页的机型、容量、内核和备份要求。下载完整安装包后，按包内 README 绑定独立工作盘。下方分组件表和独立宿主归档适合排障，单独解压宿主归档不能启动新设备。

这份手册适用于设备代号 `yudi` 的小米 Pad 6 Max 14。先准备平板需要的 Android 内核，再准备 macOS 工作盘和启动包，最后安装 Anland 和 Magisk 入口。

| 位置 | 需要准备 |
| --- | --- |
| 平板 | 实测型号 `2307BRPDCC`，16 GB RAM、1 TB 版。Android 16、带 FKI 的 Linux 5.10.272。其他配置尚未验收。 |
| 平板存储 | 工作盘需要 50 GB，另外给 Android、chroot 和运行组件留空间。若同时保留两张盘，再预留 50 GB。 |
| 电脑 | Linux 或 WSL2、USB ADB/Fastboot 和约 130 GB 的构建空间。平板镜像和原厂 boot 另做备份。 |

实测内核的启动参数包含 `mem=8G`、`fki.carve_mb=7424`。其中 7,424 MiB 是 FKI 预留区，Android 实报总 RAM 约 7.54 GiB。这些是已验收配置，最低内存要求仍待测。 [小米官方规格](https://www.mi.com/xiaomi-pad-6-max/specs)

电脑同时连着多台 Android 设备时，先运行 `adb devices -l`。把当前终端的 `ANDROID_SERIAL` 设为 yudi 的实际序列号，用 `adb shell getprop ro.product.device` 确认输出为 `yudi`。Linux / WSL 使用 `export ANDROID_SERIAL=实际序列号`，PowerShell 使用 `$env:ANDROID_SERIAL="实际序列号"`。

## 安装包清单

一次可以启动的安装不能只包含 macOS `disk.raw`。把下面这些同一次发布或同一次验证记录中的文件放进独立 release 目录，记录每个文件的 SHA-256，并且不要把 Apple 系统镜像、KC、trust cache、厂商固件或个人配置推到公开仓库。

| 文件 | 公开来源或生成方式 | 设备目标 |
| --- | --- | --- |
| Android FKI `boot.img` | `gki-kernel-5.10-xiaomi-pad6max` 的匹配固件预发布，见 [内核教程](KERNEL.md) | 对应 boot 槽 |
| `yudi_dma16.ko`、`yudi_scanout.ko`、`xnu.ko` | 安装包的 `modules/` 或 Actions 的 `Build yudi FKI modules` | 安装包的私有运行目录，按 DMA16、scanout、XNU 的顺序加载 |
| `yudi-host-display-linux-arm64.tar.gz` | `Build yudi host display stack` 的 `yudi-host-display-linux-arm64` artifact | ARM64 Debian chroot 内同一个版本目录 |
| `yudi-host-runtime-linux-arm64.tar.gz` | `Build yudi host display stack` 的 `yudi-host-runtime-linux-arm64` artifact | `/data/adb/yudi-macos/releases/<revision>/`（自包含运行包：`bin/`、`lib/`、`share/`，不依赖 chroot） |
| `XnuCpuMetal-arm64e.bundle.tar.gz` 和 `SHA256SUMS` | `Build yudi Metal guest bundle (arm64e)` 的 `yudi-guest-metal-arm64e` artifact | 访客 `/Library/GPUBundles/XnuCpuMetal.bundle`，步骤见[访客 bundle 安装](INSTALL-GUEST-BUNDLE.md) |
| `yudi-macos-magisk.zip`、`anland-daemon-linux-arm64.tar.gz` | `Build public components` 的 `yudi-open-components` artifact | Magisk 模块与设备 daemon |
| Anland APK | `Build patched Anland Android app` 的 `anland-yudi-unsigned-apk` artifact | 用长期保留的密钥签名后安装到 Android |
| `disk.raw`、`kc.bin`、`trustcache.bin`、APFS UUID | 按[基础盘教程](BUILD-IMAGE.md)和对应 XNU 配方在本地生成 | 私有工作盘和启动器 |
| `start.sh`、`active.conf` | 使用本设备的 disk、KC、trust cache 和显示进程路径配置；bundle 模式直接使用同目录的 `bin/`、`lib/`、`share/` | `/data/adb/yudi-macos` 运行根目录（`releases/<revision>/start.sh` 与运行包同目录） |

`yudi-metal-components-arm64e` 只是 Metal 构建的中间产物，不要拿它代替完整访客 bundle。Anland 未签名 APK 也不能直接覆盖使用其他签名的现有安装。

运行包（`yudi-host-runtime-linux-arm64.tar.gz`）是自包含的：解包到 `/data/adb/yudi-macos/releases/<revision>/` 后，`start.sh` 直接使用同目录的 `bin/`、`lib/`、`share/`，不需要 chroot。启动脚本随运行包一起分发，两者版本配对。设备端安装：

```sh
adb push yudi-host-runtime-linux-arm64.tar.gz /data/local/tmp/
adb push tools/device-launch/install-runtime.sh /data/local/tmp/
adb shell su -c 'sh /data/local/tmp/install-runtime.sh /data/local/tmp/yudi-host-runtime-linux-arm64.tar.gz 0.1.0-alpha.1'
```

第三个参数可选，给出已解压的 Magisk 模块目录（`Build public components` 的 `yudi-macos-magisk.zip` 解开）时一并安装到 `/data/adb/modules/yudi.macos.launcher`。安装脚本统一属主与权限、写入 `active.conf`（含 `start.sh` 的 SHA-256）并执行 `launch.sh --check` 校验；随后在 Magisk 模块卡点「操作」启动。

## 1. 安装 yudi 专用 Android 内核

**原厂 Android 内核无法直接启动这套 macOS。** 需要启用内置 `CONFIG_FKI=y` 的 yudi 5.10.272 构建，以及和该内核 ABI 匹配的 `xnu.ko`、`yudi_dma16.ko`、`yudi_scanout.ko` 与原厂 `msm_kgsl.ko`。

1. 在当前 Android 开启 USB 调试，用电脑核对设备并记录固件与当前活动槽位。

   ```sh
   adb devices
   adb shell getprop ro.product.device
   adb shell getprop ro.build.fingerprint
   adb shell getprop ro.boot.slot_suffix
   adb shell df -h /data
   ```

2. 备份 Android 用户数据，并保留与当前固件和槽位匹配的原厂 `boot.img` 及恢复途径。锁定设备需要按小米的设备解锁流程办理。解锁 bootloader 会清除用户数据。 [AOSP 解锁行为](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)
3. 如果设备是 `yudi` 且固件版本为 `OS3.0.306.4.WMHCNXM`，从 [内核预发布](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.1) 下载 FKI9 `boot.img` 和 `SHA256SUMS`。在电脑上运行 `sha256sum --check SHA256SUMS`，确认返回 `OK`。镜像包含 KernelSU。其他固件组合请使用与自身固件匹配的构建。 [下载和校验命令](KERNEL.md#下载实机对应的-android-boot-镜像)
4. 在已解锁且固件支持临时启动的设备上，先用下面的命令试启动。确认 `fastboot getvar product` 显示 `yudi`，记下 `current-slot`。临时启动不会写 boot 分区。

   ```sh
   adb reboot bootloader
   fastboot devices
   fastboot getvar product
   fastboot getvar current-slot
   fastboot boot ./yudi-5.10.272-fki9-carve7424-shm1024-ksu-boot.img
   ```

5. Android 正常启动后检查版本、root 和 FKI。`/proc/config.gz` 只在内核暴露构建配置时存在，缺失时对照该 boot 镜像的构建配置和模块 ABI。

   ```sh
   adb shell uname -r
   adb shell su -c id
   adb shell su -c 'zcat /proc/config.gz | grep "^CONFIG_FKI=y$"'
   adb shell cat /proc/cmdline
   ```

临时启动并完成上述检查后，如需永久安装，回到 fastboot，只写已确认的活动槽。下例对应活动槽 `a`。如果实际显示 `b`，将命令里的 `a` 改为 `b`。在开始前要已有同固件、同槽位的原厂 boot 备份。

```sh
adb reboot bootloader
fastboot getvar current-slot
fastboot --slot=a flash boot ./yudi-5.10.272-fki9-carve7424-shm1024-ksu-boot.img
fastboot reboot
```

如果 Android 无法启动，回到 fastboot，并用之前保存的匹配镜像和槽位恢复。归档中的早期 `6400 MiB` 配方对应另一轮实验，请按当前启动包记录配对。

## 2. 生成基础盘，准备设备启动包

### 从已有冷备份恢复工作盘

已有停止访客后保存的工作盘和 SHA-256 清单时，可直接从备份恢复。以下命令适用于 gzip 格式，在存放备份的机器上用 shell 执行。先进入备份目录，将两个文件名替换成实际名称。本项目实机备份解压后需要 50,000,000,000 字节，请在可写且空间足够的卷上创建工作目录。

```sh
(
  set -eu
  umask 077
  archive=work-disk.img.gz
  checksum=work-disk.img.gz.sha256
  sha256sum -c "$checksum"
  workdir=$(mktemp -d ./yudi-work.XXXXXX)
  gzip -dc "$archive" > "$workdir/disk.img.partial"
  mv "$workdir/disk.img.partial" "$workdir/disk.img"
  wc -c "$workdir/disk.img"
)
```

校验清单中的文件名应与归档相同，校验值取自制作备份时的记录。解压中断会留下 `.partial`。如果归档已在平板上，可以在设备 shell 内原地恢复。保留压缩归档，使用解出的工作盘启动，并继续核对下面的配套文件。

### 首次生成基础盘和准备配套文件

首次安装时，在电脑上按[镜像下载与基础盘教程](BUILD-IMAGE.md)从公开 Tart 仓库下载原始镜像，并生成 `disk.raw`。保留这张基础盘，再复制一份作为可写工作盘。只复制到设备上还不能启动 macOS，启动前要准备好以下同一版本的文件。

| 组件 | 用途 |
| --- | --- |
| FKI 对应的 `xnu.ko`、`yudi_dma16.ko`、`yudi_scanout.ko` 和匹配的原厂 KGSL | 在 Android 加载访客，提供共享缓冲和 GPU 接口。三个项目模块按 DMA16、scanout、writer 的顺序加载，构建入口见[运行组件教程](BUILD-RUNTIME.md)。 |
| `kc.bin`、`trustcache.bin`、该工作盘的 APFS 卷标识 | 用对应 XNU 配方启动这份工作盘。启动器里的 UUID 必须从所用工作盘得到。 |
| 当前开发版 XNU 启动参数 | 对 ad hoc 签名的本项目 Metal 插件，传入 `amfi_get_out_of_my_way=1 lp-sip0=0x802`。通用启动器默认使用等价的 `lp-sip0=2050`。自定义启动脚本若覆盖默认参数，必须显式保留它们。 |
| 装好配套 Metal2Vulkan、Turnip 等库的可写工作盘 | 为访客提供对应的图形组件。 |
| Android 上的宿主 chroot、renderer、daemon、显示桥和启动脚本 | 建立宿主 GPU 服务和 Android 显示链路。Anland 与启动器应使用同一个配置的 socket。 |

[源码清单](SOURCE-MANIFEST.md)列出了早期实机基线的已知摘要和源码。公开构建当前覆盖基础盘、部分开放组件和 FKI 补丁。**从新生成的基础盘自动补齐访客 overlay、KC、设备启动配置，仍没有已经验收的一键安装包。** 如果没有这一套配件，先完成电脑端基础盘与源码构建。其余步骤适用于已有匹配运行包、准备在自己设备上安装的用户。

`amfi_get_out_of_my_way=1` 会广泛放宽 AMFI 的代码签名、库加载和 JIT 检查。它是当前个人开发版的启动配置，只在自己的测试系统中使用。生产方案仍需完成专用签名和自有 trust cache。

APFS 文件写入有主机挂载和访客写盘两种路径。旧版 Runbook 记录 Linux/WSL 主机用匹配内核的 `apfs.ko` 配合 loop 挂载 APFS 卷后写入。Android 侧的 `stage_to_image.sh` 也留有直接挂载尝试，但设备上的 `/data/local/tmp/xnu/apfs.ko` 是 x86-64、针对 WSL `6.18.58.1-microsoft-standard-WSL2` 的构建，不能加载到当前 ARM64 `5.10.272` 内核。对该 Android 内核试编外置 APFS 模块时，GKI `modpost` 因缺少所需 VFS 导出符号而失败，因此 Android Linux 自身挂载 APFS 的路径尚未验证。

项目已有 Android 控制的访客写盘路径。`xnu.ko` 将 `disk=` 指向的工作盘文件作为可写虚拟磁盘提供给 macOS 访客，访客中的 `XnuDisk` 再让 APFS 挂载卷。`hostdisk=payload.img hostdisk_rw=0` 提供另一块只读 payload 盘，访客可从 `/dev/md0` 用 `dd` 读出 payload，再通过 APFS 写入 Data 卷。2026-12-07，我在可丢弃磁盘副本上完成了 16 MiB 的最小写入，停止并重启访客后只读挂载读回，SHA-256 与源 payload 一致。[XnuDisk 实现](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp) · [旧版 Linux/WSL 盘准备 Runbook](../source/yudi-integration/macos27/docs/RUNBOOK.md#8-盘准备)

完整访客图形 bundle 的安装步骤、payload 对齐、签名校验、覆盖与回滚命令见[通过 XnuDisk 安装访客图形 bundle](INSTALL-GUEST-BUNDLE.md)。该流程只操作工作盘副本，不能替代与本机匹配的 KC、trust cache 和启动器。

把已准备好的工作盘推到设备上有足够空间的新路径。下列示例使用 `/data/local/tmp/yudi-macos-preview`。把该路径和工作盘的启动参数同步到自己的设备启动器，勿覆盖在用盘。

```sh
adb shell df -h /data
adb shell mkdir -p /data/local/tmp/yudi-macos-preview
adb push /path/to/yudi-work-disk.raw /data/local/tmp/yudi-macos-preview/yudi-work-disk.raw
adb shell sha256sum /data/local/tmp/yudi-macos-preview/yudi-work-disk.raw
```

## 3. 安装 Anland 并接入 Magisk

1. 从 `Build patched Anland Android app` 的成功运行下载并解压 APK。以下用电脑上 Android SDK Build Tools 中的命令，把下载件命名为 `anland-unsigned.apk`，再用自己的密钥库签名。已有同包名安装时，要沿用原签名才能覆盖更新。首次安装可以新建密钥库，并为今后更新保留它。 [Android APK 签名指南](https://developer.android.com/studio/publish/app-signing)

   ```sh
   zipalign -P 16 4 anland-unsigned.apk anland-aligned.apk
   apksigner sign --ks /path/to/anland.jks --out anland-signed.apk anland-aligned.apk
   apksigner verify anland-signed.apk
   adb install anland-signed.apk
   ```
2. 从 `Build public components` 下载 `yudi-macos-magisk.zip`，或运行 `python3 tools/build.py components --output out` 后取 `out/yudi-macos-magisk.zip`。在已准备好 root 与 Magisk 的设备中打开 Magisk，进入「模块」，选择「从本地安装」并选中该 ZIP。按照 Magisk 的提示重启 Android。 [Magisk 模块指南](https://topjohnwu.github.io/Magisk/guides.html#magisk-modules)
3. 按 [Magisk 接入步骤](MAGISK.md) 将匹配启动器放进版本目录、生成 `active.conf` 并核对摘要。
4. 打开 Anland，使显示界面和 Surface 就绪，再到 Magisk 的 `Yudi macOS Launcher` 卡片点「操作」。首启时核对 Anland 是否出现 macOS 登录界面，以及 Android 侧 `/sys/module/xnu` 是否存在。Action 的实机端到端接入尚待验收，项目基线使用已配好的设备启动器。

### 首次登录和解锁

用本教程的 Tart macOS 基础盘新建访客时，默认用户名和锁屏密码都是 `admin`。如果从已有工作盘或备份恢复，使用该账户在盘上保存的密码。 [Tart 27.2 基础镜像配置](https://github.com/cirruslabs/macos-image-templates/blob/main/templates/vanilla-golden-gate.pkr.hcl)

## 升级与恢复

先从 macOS 正常关机，再备份工作盘和对应的启动包、Android 内核、配置与 SHA-256。更新组件时用新的版本目录和独立工作盘，保留旧目录。回退时让 `active.conf` 指回旧启动器，并使用与旧运行包配套的盘。Magisk 模块的安装与启动动作本身不刷写分区。 [验证记录](VALIDATION.md) · [已知缺陷](RELEASE-NOTES.md)
