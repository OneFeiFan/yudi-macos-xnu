# 从 GitHub Actions 取得 yudi 安装包

> **实机范围**　50 GB 冷备份、匹配的 Android FKI 和已安装的 Anland 客户端已通过桌面验收。参见[实机对应安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48967619259)和[启动记录](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/CI-20261212.md#独立盘首次启动)。该包较早的说明仍提及登录故障，包内 e08f628 访客内核已包含修复。不要把它与早期预发布 boot 混用。新建 Tart 盘和全新设备仍需独立验收。

只适用于小米 Pad 6 Max 14（yudi）。先核对[设备、解锁风险和空间要求](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/INSTALL.md)。主机用 Linux 或 WSL2、更新过的 Python 3.10 以上版本和 adb。以下命令在 Bash 下执行，不需要克隆仓库、编译驱动或安装 Xcode、NDK、Rust。

## 已安装的设备

请先看随包的 `UPGRADE.md` 或[在线升级说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/UPGRADE.md)。旧版设备首次接入时直接下载含 `updates.py` 的新安装包。在原访客运行时用 `upgrade` 暂存差异，保存工作后用 `apply` 试启动。桌面确认后使用 `confirm`，异常时使用 `rollback`。保留原工作盘，不需要重新传输镜像。启动模块里的 WebUI 可查看 GitHub Releases。

## 自动安装入口

**第一次安装**　准备自己的 macOS 27.2（26B123）系统盘，下载并解压本次 Actions 的 `yudi-install-kit`。无需从能启动的旧设备导出文件。新版安装器会在电脑上自动生成 `kc.bin`、`trustcache.bin` 和 `trustcache-manifest.json`。本流程针对 Linux x86_64 或 WSL2 x86_64。Android 内核仍由独立仓库提供。

直接使用下方 `install` 即可。也可以先断开平板，在安装包根目录单独准备这三个文件。这一步不读取系统盘、不连接设备，第一次需要电脑能访问 Apple CDN。

```bash
python3 -B yudi.py inputs
# 看到 YUDI_INPUTS_READY 后，可在同一状态目录断网复用
python3 -B yudi.py inputs --offline
```

首次合计只请求约 23.6 MB 的原厂 KC 和静态缓存。安装器只接受指定范围，服务器返回整包时会停止。公开安装包提供本次 4 个签名组件的清单和 Actions 预期摘要，不含 Apple 原始数据或私钥。与公开清单不符时停止，不能拿只有 4 条记录的 `guest-metal.trustcache` 代替完整文件。

**已经有配套包**　可以沿用旧版本的 `--firmware` 目录或 ZIP。安装器优先选择明确指定的输入，然后检查与系统盘同名的 `.yudi-inputs.zip` 和同级 `firmware/`。已有文件出错时会停止，避免静默更换。旧设备更新启动器时请使用原来配套的文件，见下方 `reuse`。在新状态目录做全新安装时，系统盘旁不要混放其他版本的配套包。

```bash
# 可选。把当前版本配套包保存在本机，输出文件不得已存在
disk="$HOME/yudi-inputs/mac.img.zst"
python3 -B yudi.py pack --disk "$disk" --offline
```

**适用范围**　小米 Pad 6 Max 14（yudi），已匹配 Android 5.10.272 FKI，已启用 root，ADB 已授权。请先读[设备和备份要求](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/INSTALL.md)。设备解锁可能清除数据。安装器不刷 Android 分区、不卸载已有应用、不切默认工作盘、不自动重启。这里的自动流程从已有合法输入开始。

1. 在 Linux 或 WSL2 的 Linux 目录解压 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 成功任务的 **yudi-install-kit**。也可以用已登录的 GitHub CLI 和仓库中的 [get-yudi-kit.py](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/tools/get-yudi-kit.py) 自动下载。执行 `python3 -B get-yudi-kit.py` 后进入 `yudi-kit`。脚本按分支选择成功构建，核对来源、运行号、GitHub ZIP 摘要、逐文件清单和提交号。可用 `--run` 固定版本。复刻者指定自己的 `--repo 所有者/仓库 --branch 分支名`。只运行自己信任的构建。
2. 使用更新过的 Python 3.10 以上版本、ADB 和 GNU coreutils。首次安装 Anland 还需 JDK 与 apksigner。Ubuntu 可用 `sudo apt install python3 adb zstd default-jdk-headless apksigner`。WSL 优先使用 Windows 的 adb.exe，用环境变量 ADB 可指定另一份可执行文件。ADB 同时连接手机和平板时只自动选中唯一的 `device:yudi`。连接多台 yudi 时传入 `--serial`。所有命令在解压根目录执行。
3. 准备本地 raw、zstd 或 gzip 格式的 26B123 系统盘。首次安装使用与安装包匹配的兼容系统盘。压缩备份需在电脑留足解压空间，平板需容纳独立工作盘并保留 2 GiB 以上余量。
4. `inputs`、`plan`、`install` 和 `stage` 等命令共用同一 `--state`。已在电脑生成配套文件后可以添加 `--offline`。未准备这些文件时省略它。完全离线的另一台机器可带上 `pack` 保存的 ZIP。

```bash
disk="$HOME/yudi-inputs/mac.img.zst"
python3 -B yudi.py plan --disk "$disk"
# 先保存工作并正常停止旧访客。以下命令会向设备写入全新的工作盘。
python3 -B yudi.py install --disk "$disk"
```

`plan` 在电脑核对访客输入，缺少系统静态缓存时会按需取回这一小段数据。它只读检查设备、内核版本、关键接口、可用空间和 Anland 包名。它不验证外部厂商驱动 ABI 或桌面。需要完全不连接设备时，`python3 -B yudi.py offline --disk "$disk"` 会在电脑上完成解压、识别 APFS、校验 KC、模拟绑定和 Magisk 配置检查。它不生成可误装的虚拟版本。

`install` 自动选择已启用的客户端。两个版本并存时优先使用实际拥有 SurfaceView 的包，后续沿用保存的选择。都未显示时优先使用已经过实机验证的 yudisafefence 版。可用 `--consumer` 指定已安装的包名。缺少客户端时在电脑本地生成长期密钥、签名、验签，再用 adb 安装。它会校验本地盘和上传副本的一致性，生成独立目录、绑定磁盘、暂存、安装访客组件、等待回执、启动，并同时核对共享帧数据和显示桥状态。看到 `YUDI_SHARED_FRAME` 后请确认 Finder 可以交互。不要把一帧成功当作完整桌面验收。也可用 `--no-start` 暂停在访客安装完成处。

| 按需使用 | 行为 |
| --- | --- |
| `--raw-sha256 摘要` | 从备份清单取得解压后原始盘的 SHA-256，额外核对来源 |
| `stage` 和 `finish` | 已有访客运行时用 `stage --disk "$disk"` 将新工作盘和运行包暂存到独立目录，不向访客写入或切换默认项。保存工作并正常关闭旧访客后，在同一个 `--state` 下执行 `finish` 完成安装和首次启动，不重复传盘。必须使用同一份安装包。 |
| `--network-dns auto` 或 `--network-dns 地址` | `auto` 读取当前 Android 默认网络的 IPv4 DNS，并在装配时写入所选地址。 用自己选择的可达 IPv4 DNS 启用访客联网。仅处理 xnu0，提供 DHCP 和用户态 IPv4 转发。默认关闭，拒绝已被管理的接口。不会修改全局防火墙、默认路由或 Android DNS。进程就绪不能证明已联网 |
| `python3 -B yudi.py sign` | 仅在电脑生成并验签 Anland APK。每次复用同一身份目录，密钥不上传 |
| `python3 -B yudi.py start` 或 `status` | 启动已装版本或检查本次启动的呈现证据。不会重新安装 |
| `python3 -B yudi.py module` | 识别 KernelSU 或 Magisk 并向对应管理器提交模块。已有匹配模块时跳过，其他版本保留。需要重启时由设备持有人安排 |
| `python3 -B yudi.py select --confirmed-desktop` | 仅在看到共享帧、手动确认桌面可用并正常关闭访客之后执行。备份、切换、校验默认项，失败时恢复 |
| `python3 -B yudi.py restore` | 停止访客后恢复本次切换前的配置。当前项已被别人换过时拒绝覆盖。首次选择前没有配置时恢复到未选择状态 |

### 更新启动器或联网组件，沿用已传的工作盘

已有正常运行的安装包访客，且访客图形载荷、KC 和配套开发固件均相同时，优先使用 `reuse`。先保留当前访客运行，让工具从 Android 读取工作盘路径、文件编号、大小和 APFS 卷标识。在**新版安装包**目录执行以下命令，用新的状态目录保存这次绑定结果。

```bash
state="$HOME/.local/share/yudi-kit/upgrade-01"
python3 -B yudi.py reuse --state "$state" --firmware "$HOME/yudi-inputs/mac.img.zst.yudi-inputs.zip" --network-dns auto
# 出现 YUDI_REUSED_DISK 后，保存工作，正常关闭旧访客并释放 XNU 模块。
python3 -B yudi.py start --state "$state"
```

`reuse` 只暂存新的运行包。它不读取电脑上的整盘，不向工作盘写入访客组件，不更改默认项，也不会停止当前桌面。第二步 `start` 才从同一块盘启动。这个流程没有独立的磁盘快照，启动后产生的系统写入仍在原工作盘上。需要隔离测试时再用独立盘。若载荷、固件或盘身份不同，工具会停止。它不会自动重装或切换成整盘上传。此模式无需 `finish`，不启用联网时省略 `--network-dns auto`。

**首次安装中断**　默认状态目录为 `~/.local/share/yudi-kit/current`，也可为新版本指定空的 `--state` 目录。所有子命令使用同一目录。需备份其中的 `identity/`、`session.json`、设备上的工作盘和配套 keystore。更换目录前请保留原有签名身份。不要公开这些文件。大盘按 256 MiB 分块压缩传输。每写完一块就保存进度。若 USB 中断，在原设备、原安装包、同一 `--state` 下重跑原命令，从最后一个已确认的块续传。最后比对完整磁盘 SHA-256，通过才会启用工作盘。断开连接导致无法判断是否已写入访客或是否已经启动时，安装器停止并保留现场，不会盲目重复写盘。请查看 `session.json`、平板工作盘旁的 `.yudi/setup-*.log` 与 `.yudi/visible-ab/`。

**Android 内核**　内核由[独立项目](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)维护。只有需要取得新 boot 时才执行 `python3 -B yudi.py kernel`。该命令下载并校验上游发布件，包含预发布，排除缺少同步接口的 pre.1。不会刷机。已安装配套内核请直接进行预检。

## 分步安装和排障

以下保留手动命令，自动安装已完成的步骤不用再执行。

### 1. 只下载一个包

登录 GitHub，在 [Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 打开 **Build yudi installation kit** 的成功记录，在底部 Artifacts 下载 **yudi-install-kit**。解压到空目录，在解压根目录执行以下命令。把本机输入、输出和备份放在包外。

```bash
sha256sum -c SHA256SUMS
python3 -B prepare.py --check
cat REVISIONS.json
```

| 目录 | Actions 提供的内容 |
| --- | --- |
| network | 可选 xnu0 用户态 IPv4 组件和依赖声明 |
| modules | 配套 FKI 源码编出的 xnu、yudi_dma16、yudi_scanout 和接口版本清单 |
| kernel | arm64e XNU 内核、8 个编译好的驱动、离线装配与校验工具 |
| host | 自带运行库的渲染器、显示桥和共享传输组件 |
| guest/release | Metal、M2V、Vulkan loader、Turnip 的配套载荷和访客安装事务 |
| components | KernelSU / Magisk 启动模块（含 WebUI）、Anland 守护进程 |
| anland | 未签名 APK。已有兼容客户端可保留，首次安装使用自己的长期签名密钥 |

单独的 `yudi-device-kit` 只是图形和应用子包，缺少两个内核任务的产物。复刻仓库时将含本工作流的分支设为默认分支并启用 Actions。选择 **Run workflow** 后所有构建任务使用同一提交，任一必需任务失败都不会发布安装包。候选分支推送时，使用 `INPUTS.json` 记录的固定归档与当前网络组件合包，固定每份的构建号、源码提交和 ZIP 摘要。后续手动构建不依赖这些临时归档。不要把不同构建的清单和动态库混用。

### 2. 准备设备与独立工作盘

[Android 内核要求](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/KERNEL.md)包含设备固件和备份步骤。可刷写的 Android boot 不在本包内。必须匹配 5.10.272 FKI 并导出 fki_file_sync，单看版本号不足以判断兼容性。既有预发布 boot 没有这个接口时应停下，不要强制加载模块。已运行的环境先保留原盘、工作盘、配套 keystore、整个 release 和 active.conf。

已有 zstd 冷备份时完全跳过 Tart 下载。确保电脑和设备各自都有足够容纳新工作盘的空闲空间。下例备份的原始大小为 50,000,000,000 字节。对应的两个摘要从制作备份时的记录取得。若已经有验证过的独立 raw 副本，先设定 `work` 为其所在目录，文件名用 `disk.img`，设置 `ANDROID_SERIAL` 和 `RAW_SHA256`，从识别卷标识开始。

```bash
set -euo pipefail
umask 077
: "${ARCHIVE:?}" "${ZST_SHA256:?}" "${RAW_SHA256:?}" "${ANDROID_SERIAL:?}"
printf '%s  %s\n' "$ZST_SHA256" "$ARCHIVE" | sha256sum -c -
work=$(mktemp -d ../yudi-work.XXXXXXXX)
zstd -dc --long=31 "$ARCHIVE" >"$work/disk.partial"
printf '%s  %s\n' "$RAW_SHA256" "$work/disk.partial" | sha256sum -c -
mv "$work/disk.partial" "$work/disk.img"
```

在同一终端执行。选一个还不存在的设备目录，不要使用原盘、硬链接或软链接。ADB 同时连接多台设备时始终指定序列号。

```bash
set -euo pipefail
umask 077
: "${work:?}" "${ANDROID_SERIAL:?}" "${RAW_SHA256:?}"
python3 -B disk_layout.py "$work/disk.img"
dev=(adb -s "$ANDROID_SERIAL")
dir=/data/local/tmp/yudi-work-01
disk=$dir/work.img
"${dev[@]}" shell "umask 077 && mkdir $dir"
"${dev[@]}" push "$work/disk.img" "$disk.partial"
test "$("${dev[@]}" shell "sha256sum $disk.partial" | cut -d' ' -f1)" = "$RAW_SHA256"
"${dev[@]}" shell "chmod 600 $disk.partial && mv -n $disk.partial $disk"
read -r inode bytes < <("${dev[@]}" shell "stat -c '%i %s' $disk" | tr -d '\r')
```

### 3. 装配与绑定

在同一状态目录生成或复用本机配套文件。输入由[锁定版本的 DroidVM 清单工具](https://github.com/Droid-VM/macOS-DroidVM/tree/524d27bf57ae92375aa39e3a81e11727c08973ff/scripts)确定。安装器按 26B123 的 vma2macosap 清单核对两个原厂成员的 SHA-384，并使用 Actions 随包构建的 [Apple LZFSE 解码器](https://github.com/lzfse/lzfse/tree/e634ca58b4821d9f3d560cdc6df5dec02ffc93fd) 解包 KC。解包后核对原厂摘要、8 个驱动和最终 KC 摘要。用户也可通过 `--stock-kc` 提供对应的未压缩原厂 KC。

```bash
python3 -B yudi.py inputs --state "$work/inputs" > "$work/inputs.log"
FW_DIR=$(sed -n 's/^YUDI_INPUTS_READY //p' "$work/inputs.log")
test -n "$FW_DIR" && test -d "$FW_DIR" || exit 1
python3 -B prepare.py --firmware "$FW_DIR" --disk "$disk" \
  --disk-inode "$inode" --disk-bytes "$bytes" \
  --disk-image "$work/disk.img" \
  --consumer com.anland.consumer --output "$work/prepared"
```

`--disk-image` 指向本次传输用的电脑端 raw 文件。`--disk` 是平板上的独立工作盘路径。工具只读 GPT、APFS 检查点和卷元数据，不挂载镜像。它按 System 卷和配对的 Data 卷组识别启动编号，不检查系统文件是否齐全。必须先确认电脑和设备文件的 SHA-256 相同，文件大小相同不足以确认来源。

自动识别适用于本项目的单个 Apple_APFS 分区、4 KiB 容器块、单层容器对象映射和唯一 System/Data 卷组。备份没有配套 UUID 清单时可以直接使用上面的命令。其他布局请用制盘工具记录的 `--root-uuid` 和 `--boot-uuid` 替换 `--disk-image`。若 Preboot 下的启动目录名与卷组编号不同，手工模式另传 `--preboot-uuid`。遇到校验错误先检查镜像完整性。已装早期客户端时可选 `--consumer com.anland.consumer.yudisafefence`。工作盘重新复制后需要按新的 inode 绑定。

### 4. 暂存，保留现有启动选择

```bash
rev=$(sed -n 's/^revision=//p' "$work/prepared/candidate.conf")
sha=$(sed -n 's/^launcher_sha256=//p' "$work/prepared/candidate.conf")
archive=$work/prepared/$rev.tar.gz
digest=$(sha256sum "$archive" | cut -d' ' -f1)
"${dev[@]}" push "$archive" stage-kit.sh "$dir/"
"${dev[@]}" shell "su -c 'sh $dir/stage-kit.sh $dir $sha $digest'"
```

看到 `YUDI_KIT_STAGED` 表示已将独立目录放在平板上。该步骤不会开机、刷 boot、覆盖工作盘或改 active.conf。

### 5. 在新盘安装插件并启动

使用当前独立安装包顶层的脚本。不要运行早期归档里绑定其他磁盘的安装脚本。先在原桌面保存文件并安全停止原访客，确保原会话没有占用 xnu、yudi_scanout、yudi_dma16。安装器遇到已有模块时直接停止。已装好本次插件的工作盘可以跳过安装步骤。

```bash
"${dev[@]}" push install-kit-guest.sh "$dir/"
"${dev[@]}" shell "su -c 'sh $dir/install-kit-guest.sh $sha'"
```

看到 `YUDI_GUEST_INSTALLED` 表示单用户访客已完成这次安装、同步并退出。缺少回执时保留现场，查看工作盘旁的 `$disk.yudi/setup-*.log`。脚本不会自动重启 Android。原盘、备份和 active.conf 均不参与此次写盘。

工作盘同级的 `$disk.yudi/` 为 root 私有目录，包含控制台、输入、keystore 和只读安装载荷副本。程序留在受保护的 release 目录，访客 I/O 使用工作盘目录，无需修改 Android 安全策略。备份工作盘时一并保存其 keystore，勿将此目录公开。

确认已有可用的 Anland 客户端后，从自己的版本目录启动。

```bash
"${dev[@]}" shell "su -c 'sh /data/adb/yudi-macos/releases/$rev/start.sh'"
```

查看工作盘旁的 `$disk.yudi/visible-ab/` 中的启动和帧日志，确认桌面可交互且持续呈现共享帧。安装器会检查 8 个驱动的名称以及 `xnu.ko` 对磁盘同步、网络收发接口的依赖。访客 `XnuEthernet` 和 Android `xnu0` 提供虚拟链路。默认不配置外网转发、DHCP 和 DNS。Anland 的显示连接使用本地 socket，无需外网。

如果 `WindowServer` 存活，但 `loginwindow` 的诊断报告提示缺少 `/usr/lib/libLaunchServicesSupport.dylib`，请停止切换版本。记录访客版本、构建号和工作盘来源，核对访客能否解析 OS Cryptex 中的库。出现少量共享帧、安装成功回执或安装包校验通过，都不能代替桌面验收。

装配时会在电脑的临时目录用同包 Magisk 模块检查待选版本，不会写入设备的默认配置。首次手动启动通过后再按 [Magisk 说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/MAGISK.md) 选择 candidate.conf 对应的版本。原配置和原盘要配套保留。当前工作流不含系统盘、Android 厂商启动镜像、个人密钥或访客私有固件。尚未验证一台完全空白的设备能从本包自动完成首次安装。
