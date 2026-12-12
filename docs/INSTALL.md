# 在小米 Pad 6 Max 上安装与启动

本指南只适用于小米 Pad 6 Max 14（`yudi`）。先检查 Android 内核，再下载 macOS 系统盘。已在兼容内核上用冷备份恢复到桌面，从全新 Tart 盘首次启动仍待验证。[实机测试范围](DEVICE-20261212.md#独立工作盘组合压力测试)

> **先看[内核对照表](KERNEL.md#如何选择内核)。** [FKI 预发布 pre.2](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2)（内核 `46dc5ca9`）已提供磁盘同步接口，只完成离线检查。早期 `pre.1` 已撤下。本页的实机图来自已运行的 `958a83d6`。

## 设备和空间

| 位置 | 需要准备 |
| --- | --- |
| 平板 | 实测型号 `2307BRPDCC`，16 GB RAM、1 TB 版。Android 16、带 FKI 的 Linux 5.10.272。其他配置尚未验收。 |
| 平板存储 | 本次工作盘为 50 GB。安装器要求空闲空间大于解压后盘大小加 2 GiB，建议至少留 60 GB。每多保留一份同样大小的盘，再加 50 GB。 |
| 电脑 | x86_64 Linux 或 Windows + WSL2，USB 数据线和 ADB/Fastboot。从零制盘建议预留约 130 GB。已有压缩备份时，另留足解压空间。 |

实测内核的启动参数包含 `mem=8G`、`fki.carve_mb=7424`。其中 7,424 MiB 是 FKI 预留区，Android 实报总 RAM 约 7.54 GiB。这些是已验收配置，最低内存要求仍待测。 [小米官方规格](https://www.mi.com/xiaomi-pad-6-max/specs)

电脑同时连着多台 Android 设备时，先运行 `adb devices -l`。把当前终端的 `ANDROID_SERIAL` 设为 yudi 的实际序列号，用 `adb shell getprop ro.product.device` 确认输出为 `yudi`。Linux / WSL 使用 `export ANDROID_SERIAL=实际序列号`，PowerShell 使用 `$env:ANDROID_SERIAL="实际序列号"`。

## 用 Actions 安装包首次安装

1. 按[第 1 节](#1-安装-yudi-专用-android-内核)核对机型和内核。准备好备份，开启 USB 调试，授权 ADB 并确认 root 可用。
2. 从 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 选择 `main` 上的成功构建，下载 `yudi-install-kit`。在 Linux 或 WSL2 的 Linux 目录解压。按[工具依赖说明](DEVICE-KIT.md#自动安装入口)安装 Python、ADB、签名工具等。
3. 准备 macOS 27.2（26B123）的 raw、zstd 或 gzip 系统盘。可用自己的冷备份，或按[制盘说明](BUILD-IMAGE.md)生成 `disk.raw`。制作镜像和安装使用同一台电脑即可。
4. 在解压后含 `yudi.py` 的目录运行下列命令。把 `disk` 改为自己的文件路径。首次联网时，安装器自动准备访客所需的配套文件。`plan` 会检查设备并显示可用空间。确认预检通过且平板没有正在运行的访客，再执行 `install`。

```bash
disk="$HOME/yudi-build/base-26B123/disk.raw"
python3 -B yudi.py plan --disk "$disk"
python3 -B yudi.py install --disk "$disk"
```

如需访客联网，在 `install` 命令末尾加 `--network-dns auto`。安装器负责检查并按需签名安装 Anland、传输工作盘、安装插件和启动访客。保存电脑上的状态目录及签名密钥。看到 `YUDI_SHARED_FRAME` 后，按[首次登录和解锁](#首次登录和解锁)检查桌面并配置启动入口。安装成功后可跳过下方的手动装配步骤。

## 安装包清单

一次可以启动的安装不能只包含 macOS `disk.raw`。把下面这些同一次发布或同一次验证记录中的文件放进独立 release 目录，记录每个文件的 SHA-256，并且不要把 Apple 系统镜像、KC、trust cache、厂商固件或个人配置推到公开仓库。

| 文件 | 公开来源或生成方式 | 设备目标 |
| --- | --- | --- |
| Android FKI `boot.img` | 匹配本机固件并导出 fki_file_sync 的 FKI 构建，见 [内核教程](KERNEL.md) | 对应 boot 槽 |
| `yudi_dma16.ko`、`yudi_scanout.ko`、`xnu.ko` | 安装包的 `modules/` 或 Actions 的 `Build yudi FKI modules` | 安装包的私有运行目录，按 DMA16、scanout、XNU 的顺序加载 |
| `yudi-host-display-linux-arm64.tar.gz` | `Build yudi host display stack` 的 `yudi-host-display-linux-arm64` artifact | ARM64 Debian chroot 内同一个版本目录 |
| `yudi-host-runtime-linux-arm64.tar.gz` | `Build yudi host display stack` 的 `yudi-host-runtime-linux-arm64` artifact | `/data/adb/yudi-macos/releases/<revision>/`（自包含运行包：`bin/`、`lib/`、`share/`，不依赖 chroot） |
| `XnuCpuMetal-arm64e.bundle.tar.gz` 和 `SHA256SUMS` | `Build yudi Metal guest bundle (arm64e)` 的 `yudi-guest-metal-arm64e` artifact | 访客 `/Library/GPUBundles/XnuCpuMetal.bundle`，步骤见[访客 bundle 安装](INSTALL-GUEST-BUNDLE.md) |
| `yudi-macos-magisk.zip`、`anland-daemon-linux-arm64.tar.gz` | `Build public components` 的 `yudi-open-components` artifact | Magisk 模块与设备 daemon |
| Anland APK | `Build patched Anland Android app` 的 `anland-yudi-unsigned-apk` artifact | 用长期保留的密钥签名后安装到 Android |
| `disk.raw`、`kc.bin`、`trustcache.bin`、APFS UUID | 按[基础盘教程](BUILD-IMAGE.md)和对应 XNU 配方在本地生成 | 私有工作盘和启动器 |
| `start.sh`、`active.conf` | 使用本设备的 disk、KC、trust cache 和显示进程路径配置；bundle 模式直接使用同目录的 `bin/`、`lib/`、`share/` | `/data/adb/yudi-macos` 运行根目录（`releases/<revision>/start.sh` 与运行包同目录） |

`yudi-metal-components-arm64e` 只是 Metal 构建的中间产物，不要拿它代替完整访客 bundle。Anland 未签名 APK 也不能直接覆盖使用其他签名的现有安装。

从安装包使用 `prepare.py` 生成按设备绑定的运行包。分组件下载的宿主归档只包含 ARM64 运行时和模板，不能直接当作已绑定版本写入 active.conf。使用 [安装包暂存步骤](DEVICE-KIT.md) 可保持当前版本和配置不变。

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
3. 在已运行 yudi FKI 的平板上检查版本、root 和安装器要求的三个接口。已有配套内核时无需刷机。

   ```sh
   adb shell uname -r
   adb shell su -c id
   adb shell "su -c 'grep -w fki_file_sync /proc/kallsyms'"
   adb shell "su -c 'grep -w fki_net_recv /proc/kallsyms'"
   adb shell "su -c 'grep -w fki_net_send /proc/kallsyms'"
   adb shell cat /proc/cmdline
   ```

4. 设备代号应为 `yudi`，内核版本应为 `5.10.272`，root 应返回 `uid=0`，三条 `grep` 均应找到对应符号。若接口缺失，用安装包的 `python3 -B yudi.py kernel` 从[配套内核项目](KERNEL.md)取得发布件，按内核项目说明安装、验证并保留恢复能力。没有匹配版本请停止，不要强制加载模块。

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
| 配套插件及其清单 | 由访客从只读安装载荷写入工作盘的 Data 卷，安装前后核对签名与摘要。 |
| ARM64 宿主运行时、renderer、daemon 与显示桥 | 安装包使用自带的运行库。Anland 与显示桥应使用同一套 socket 和包名。 |

从备份开始时，按[安装包说明](DEVICE-KIT.md)做传输、绑定、暂存和首次插件安装。安装脚本通过 XnuDisk 把工作盘交给访客 APFS，通过只读的 hostdisk 提供载荷。Android 本身无需挂载 APFS。安装前保留原盘，原盘与工作盘必须相互独立。首次生成的 Tart 基础盘与实测备份不是同一个输入，尚未完成从全新 Tart 盘进入桌面的验收。

## 3. 安装 Anland 并接入 Magisk

以下为手动步骤。已用 `yudi.py install` 安装的设备直接跳到[桌面检查](#首次登录和解锁)。

1. 使用安装包 `anland/` 下的未签名 APK。以下用电脑上 Android SDK Build Tools 中的命令，把下载件命名为 `anland-unsigned.apk`，再用自己的密钥库签名。已有同包名安装时，要沿用原签名才能覆盖更新。首次安装可以新建密钥库，并为今后更新保留它。 [Android APK 签名指南](https://developer.android.com/studio/publish/app-signing)

   ```sh
   zipalign -P 16 4 anland-unsigned.apk anland-aligned.apk
   apksigner sign --ks /path/to/anland.jks --out anland-signed.apk anland-aligned.apk
   apksigner verify anland-signed.apk
   adb install anland-signed.apk
   ```
2. 使用安装包里的 `components/yudi-macos-magisk.zip`。在已准备好 root 与 Magisk 的设备中打开 Magisk，进入「模块」，选择「从本地安装」并选中该 ZIP。按照 Magisk 的提示重启 Android。 [Magisk 模块指南](https://topjohnwu.github.io/Magisk/guides.html#magisk-modules)
3. 先在独立工作盘验收，再按 [Magisk 接入步骤](MAGISK.md) 选择已暂存的版本并核对摘要。
4. 打开 Anland，使显示界面和 Surface 就绪，再到 Magisk 的 `Yudi macOS Launcher` 卡片点「操作」。首启时核对 Anland 是否出现 macOS 登录界面，以及 Android 侧 `/sys/module/xnu` 是否存在。桌面检查通过后再设为默认。

### 首次登录和解锁

用本教程的 Tart macOS 基础盘新建访客时，默认用户名和锁屏密码都是 `admin`。如果从已有工作盘或备份恢复，使用该账户在盘上保存的密码。 [Tart 27.2 基础镜像配置](https://github.com/cirruslabs/macos-image-templates/blob/main/templates/vanilla-golden-gate.pkr.hcl)

打开 Finder 的「应用程序」窗口，移动窗口再关闭。确认窗口内容完整、桌面能重绘，触控操作仍有响应。共享帧回执只说明显示桥已经出帧。下图截自实机组合测试结束后，图标和壁纸会随系统盘变化。

[![测试平板上打开 Finder 的应用程序窗口](images/yudi-20261212/finder.png)](images/yudi-20261212/finder.png)

**配置日常启动入口**

1. 确认 Finder 可用后，正常关闭 macOS，等待访客完全退出。以下命令都在原安装包目录运行。如果安装时使用了 `--state`，请沿用同一路径。
2. 在电脑运行 `python3 -B yudi.py module`。已有匹配的启动模块时可以跳过这一步。
3. **先让启动模块生效。** 如果 KernelSU 或 Magisk 提示模块待生效，按管理器提示重启 Android，重新连接并授权 ADB。确认管理器中已启用 **Yudi macOS Launcher**。此时保持 macOS 关闭。
4. 在电脑运行 `python3 -B yudi.py select --confirmed-desktop` 选择已验收的工作盘。此命令会检查已生效的启动脚本，模块仍在待安装目录时无法完成。
5. 以后直接在模块卡片点击「操作」启动。首次使用仍需确认桌面正常。[启动模块说明](MAGISK.md)

## 升级与恢复

已有工作盘的设备按[原地升级与回退](UPGRADE.md)操作。先保留冷备份、签名身份与安装状态目录。`upgrade` 需要原访客运行以识别当前工作盘。暂存后保存工作，再由 `apply` 试启动。桌面可交互后用 `confirm` 确认，出现问题按说明使用 `rollback`。这些命令不会刷写 Android 启动分区。

[验证记录](VALIDATION.md) · [已知缺陷](RELEASE-NOTES.md)
