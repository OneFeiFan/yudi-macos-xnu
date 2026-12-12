# 在小米 Pad 6 Max 14 上安装 macOS

仅适用于 `yudi` 和 macOS 27.2（26B123）。本指南使用 GitHub Actions 构建的运行组件，无需自行编译驱动。已有可用桌面，直接看[原地升级](UPGRADE.md)。

> [!WARNING]
> **先备份，再决定是否刷机。** [解锁引导加载程序会清除用户数据](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)。保留与当前固件和槽位匹配的原厂 `boot.img`，确认能恢复 Android。安装器不会替你解锁或刷写 Android 分区。

## 设备和空间

| 准备项 | 要求 |
| --- | --- |
| 平板 | 实测为 `2307BRPDCC`、Android 16、16 GB 内存、1 TB 存储。需 root、USB 调试和已授权的 ADB |
| 平板空间 | 空闲空间须大于解压后的盘大小加 2 GiB。50 GB 工作盘建议留 60 GB，每多留一份盘再加 50 GB |
| 电脑 | x86_64 Linux 或 Windows + WSL2、USB 数据线、Python 3.10 或更新版本、ADB 和 Fastboot |
| 电脑空间 | 从零制盘建议留 130 GB。使用压缩备份时另留一份解压空间 |

测试内核通过 `mem=8G` 和 `fki.carve_mb=7424` 为 FKI 预留 7,424 MiB，Android 显示的总内存约 7.54 GiB。其他内存配置尚未验证。

## 用 Actions 安装包首次安装

登录 GitHub，打开 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml)，选择 `main` 上成功的构建，在 **Artifacts** 下载 **`yudi-install-kit`**。解压到 Linux 文件系统中的空目录。把系统盘和备份放在包外。

以下命令都在含 `yudi.py` 的目录用 Bash 执行。以 Ubuntu 为例，安装依赖并核对文件。

```bash
sudo apt update
sudo apt install python3 adb fastboot zstd default-jdk-headless apksigner
sha256sum -c SHA256SUMS
python3 -B prepare.py --check
```

## 1. 安装 yudi 专用 Android 内核

用 USB 连接平板。在 WSL2 中优先使用 Windows 的 `adb.exe`。连接多台设备时，先列出设备，再用 `export ANDROID_SERIAL=实际序列号` 指定平板。

```bash
export ADB="$(command -v adb.exe || command -v adb)"
"$ADB" devices -l
```

核对机型，记录固件和活动槽位。仅在已取得 root 后检查 FKI 接口。

```bash
"$ADB" shell getprop ro.product.device
"$ADB" shell getprop ro.build.fingerprint
"$ADB" shell getprop ro.boot.slot_suffix
"$ADB" shell df -h /data
"$ADB" shell uname -r
"$ADB" shell su -c id
"$ADB" shell "su -c 'grep -wE \"fki_file_sync|fki_net_recv|fki_net_send\" /proc/kallsyms'"
```

- **已有兼容内核**　设备代号为 `yudi`，内核为 `5.10.272`，root 返回 `uid=0`，三个接口都存在。确认配套模块兼容后直接进入第 2 步。
- **原厂内核或接口缺失**　先看[内核对照表和恢复要求](KERNEL.md#如何选择内核)。`python3 -B yudi.py kernel` 只下载并校验启动镜像。请按内核项目说明完成安装，再检查上述接口。没有适配本机固件的版本时请停在这里。

实机使用 `958a83d6` 内核和已安装的 Anland。当前预发布内核 `pre.2` 只通过离线检查。[实机记录](CI-20261212.md#独立盘首次启动)

## 2. 选择系统盘并安装

以下两种方式任选一种。请在安装包目录设置 `disk`，不要把两个示例依次执行。

### 从已有冷备份恢复工作盘

使用 macOS 完全关机后保存的 26B123 备份，先按备份时的清单核对 SHA-256。安装器可直接读取 raw、gzip（`.gz`）或 zstd（`.zst`），在平板上创建独立工作盘。把下方路径换成你的文件。

```bash
disk="$HOME/yudi-inputs/mac.img.zst"
```

### 没有备份时制作基础盘

按[制盘指南](BUILD-IMAGE.md)下载 Tart 镜像并生成 `disk.raw`。回到安装包目录设置路径。**全新 Tart 盘的首次桌面仍待实机验证。**

```bash
disk="$HOME/yudi-build/base-26B123/disk.raw"
```

### 预检并安装

在设置了 `disk` 的同一终端执行预检。首次运行会按需下载约 23.6 MB 的配套文件。`plan` 只读检查平板并显示可用空间，完整磁盘校验在安装时进行。

```bash
python3 -B yudi.py plan --disk "$disk"
```

确认空间足够且没有运行中的 macOS，执行安装。需要访客联网时，在命令末尾加 `--network-dns auto`。默认关闭外网转发。

```bash
python3 -B yudi.py install --disk "$disk"
```

安装器会复用兼容的 Anland，缺少客户端时在电脑上签名并安装。随后传输工作盘、核对摘要、安装访客组件并启动。保留电脑的 `~/.local/share/yudi-kit/current/` 和平板工作盘旁的 keystore。中途断线请看[续传与排障](DEVICE-KIT.md#安装中断怎么办)。

<a id="3-安装-anland-并接入-magisk"></a>

## 3. 登录桌面并配置启动入口

### 首次登录和解锁

看到 `YUDI_SHARED_FRAME` 表示显示桥已出帧。打开 Anland，登录后在 Finder 打开「应用程序」，移动再关闭窗口，检查桌面是否重绘、触控是否响应。

- [Tart 默认账户](https://github.com/cirruslabs/macos-image-templates/blob/main/templates/vanilla-golden-gate.pkr.hcl)的用户名和密码均为 `admin`，首次登录后请修改密码。
- 从备份恢复请使用盘上已有账户的密码。

[![在测试平板上打开 Finder 的应用程序窗口](images/yudi-20261212/finder.png)](images/yudi-20261212/finder.png)

### 配置日常启动

确认桌面可用后，正常关闭 macOS，按[启动模块说明](MAGISK.md)安装模块并选择工作盘。以后在 KernelSU 或 Magisk 的 **Yudi macOS Launcher** 卡片点击「操作」即可启动。

## 升级与恢复

要更新现有工作盘上的组件，请用[原地升级与回退](UPGRADE.md)。只想换回原来默认启动的工作盘，请用[恢复启动选择](MAGISK.md#恢复启动选择)。组件回退无法撤销用户文件的变化，操作前保留冷备份。
