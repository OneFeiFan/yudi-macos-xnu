# 在小米 Pad 6 Max 上安装与启动

> **首次安装前请读**　包含 0030 的访客内核已通过[冷备份恢复与桌面验收](CI-20261212.md#独立盘首次启动)。请为候选版准备独立工作盘，保留能启动的原有配置。早期 `pre.1` 的 boot 缺少[新版模块所需的磁盘同步接口](KERNEL.md#新增的磁盘同步接口)。

**自动安装**　从[准备输入与自动预检](DEVICE-KIT.md#自动安装入口)开始。新版已提供本地 APK 自动签名、全新工作盘安装与 Magisk 版本选择命令。下方手动流程用于故障定位。

**当前候选的首选入口**是 [GitHub Actions 安装包](DEVICE-KIT.md)。先阅读本页的机型、容量、内核和备份要求。下载完整安装包后，按包内 README 绑定独立工作盘。下方分组件表和独立宿主归档适合排障，单独解压宿主归档不能启动新设备。

这份手册适用于设备代号 `yudi` 的小米 Pad 6 Max 14。先准备平板需要的 Android 内核，再准备 macOS 工作盘和启动包，最后安装 Anland 和 Magisk 入口。

| 位置 | 需要准备 |
| --- | --- |
| 平板 | 实测型号 `2307BRPDCC`，16 GB RAM、1 TB 版。Android 16、带 FKI 的 Linux 5.10.272。其他配置尚未验收。 |
| 平板存储 | 工作盘需要 50 GB，另外给 Android 和运行组件留空间。若同时保留两张盘，再预留 50 GB。 |
| 电脑 | Linux 或 WSL2、USB ADB/Fastboot 和约 130 GB 的构建空间。平板镜像和原厂 boot 另做备份。 |

实测内核的启动参数包含 `mem=8G`、`fki.carve_mb=7424`。其中 7,424 MiB 是 FKI 预留区，Android 实报总 RAM 约 7.54 GiB。这些是已验收配置，最低内存要求仍待测。 [小米官方规格](https://www.mi.com/xiaomi-pad-6-max/specs)

电脑同时连着多台 Android 设备时，先运行 `adb devices -l`。把当前终端的 `ANDROID_SERIAL` 设为 yudi 的实际序列号，用 `adb shell getprop ro.product.device` 确认输出为 `yudi`。Linux / WSL 使用 `export ANDROID_SERIAL=实际序列号`，PowerShell 使用 `$env:ANDROID_SERIAL="实际序列号"`。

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
3. 在已运行 yudi FKI 的平板上检查版本、root 和同步接口。已有配套内核时无需刷机。

   ```sh
   adb shell uname -r
   adb shell su -c id
   adb shell "su -c 'grep -w fki_file_sync /proc/kallsyms'"
   adb shell cat /proc/cmdline
   ```

4. 若没有此接口，按[内核说明](KERNEL.md)核对候选内核和厂商驱动。旧版 `pre.1` 只适合历史版本。新的 Actions 输出 `Image` 为原始内核，不能直接写入 boot。制作好与本机固件、启动配置、完整性要求相符的 boot 后，先保留当前槽位的备份和恢复方法，在支持临时启动的设备上试启动。核对 3 个模块的符号版本、显示与 KGSL 后再考虑更换启动盘。当前安装包不自动刷写 Android 分区。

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

1. 使用安装包 `anland/` 下的未签名 APK。以下用电脑上 Android SDK Build Tools 中的命令，把下载件命名为 `anland-unsigned.apk`，再用自己的密钥库签名。已有同包名安装时，要沿用原签名才能覆盖更新。首次安装可以新建密钥库，并为今后更新保留它。 [Android APK 签名指南](https://developer.android.com/studio/publish/app-signing)

   ```sh
   zipalign -P 16 4 anland-unsigned.apk anland-aligned.apk
   apksigner sign --ks /path/to/anland.jks --out anland-signed.apk anland-aligned.apk
   apksigner verify anland-signed.apk
   adb install anland-signed.apk
   ```
2. 使用安装包里的 `components/yudi-macos-magisk.zip`。在已准备好 root 与 Magisk 的设备中打开 Magisk，进入「模块」，选择「从本地安装」并选中该 ZIP。按照 Magisk 的提示重启 Android。 [Magisk 模块指南](https://topjohnwu.github.io/Magisk/guides.html#magisk-modules)
3. 先在独立工作盘验收，再按 [Magisk 接入步骤](MAGISK.md) 选择已暂存的版本并核对摘要。
4. 打开 Anland，使显示界面和 Surface 就绪，再到 Magisk 的 `Yudi macOS Launcher` 卡片点「操作」。首启时核对 Anland 是否出现 macOS 登录界面，以及 Android 侧 `/sys/module/xnu` 是否存在。Action 的实机端到端接入尚待验收，项目基线使用已配好的设备启动器。

### 首次登录和解锁

用本教程的 Tart macOS 基础盘新建访客时，默认用户名和锁屏密码都是 `admin`。如果从已有工作盘或备份恢复，使用该账户在盘上保存的密码。 [Tart 27.2 基础镜像配置](https://github.com/cirruslabs/macos-image-templates/blob/main/templates/vanilla-golden-gate.pkr.hcl)

## 升级与恢复

先从 macOS 正常关机，再备份工作盘和对应的启动包、Android 内核、配置与 SHA-256。更新组件时用新的版本目录和独立工作盘，保留旧目录。回退时让 `active.conf` 指回旧启动器，并使用与旧运行包配套的盘。Magisk 模块的安装与启动动作本身不刷写分区。 [验证记录](VALIDATION.md) · [已知缺陷](RELEASE-NOTES.md)
