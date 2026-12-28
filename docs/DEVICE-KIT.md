# Yudi macOS 安装包

仅适用于小米 Pad 6 Max 14（`yudi`）、Android FKI 5.10.272 和 macOS 27.2（26B123）。包内含运行组件与安装工具，系统盘和 Android 启动镜像需另备。

> [!IMPORTANT]
> 首次使用请先读[安装指南](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/docs/INSTALL.md)，核对机型、备份和可用空间。解锁会清除用户数据。[实机桌面](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/docs/CI-20261212.md#独立盘首次启动)使用冷备份、已安装的 Anland 和兼容 FKI。全新 Tart 盘与 `pre.2` 内核尚未完成实机首启。

## 先确认图形套件

`memory_profile` 默认是 `contiguous`。本页安装步骤适用于该配置。带 `fki-extents-v1` 或 `fki-loans-v1` 后缀的包仅供[分段内存实验](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/FKI-EXTENTS.md)，要求宿主无固定内存预留，尚未实机验收。

默认构建使用 `legacy`。测试直接渲染时，在 **Build yudi installation kit → Run workflow** 选择 `graphics = b13`，下载同一次运行的 **yudi-install-kit**。两种套件共用以下安装命令。在包目录执行 `python3 -c "import json; print(json.load(open('guest/release/MANIFEST.json')).get('graphics','legacy'))"` 查看实际类型。

B13 同时更换 Android 宿主和 macOS Metal 插件。保留旧套件及工作盘备份。请勿拼装不同运行的文件。B13 已做离线装配测试，新包实机首装、升级和回退待验收。

### 橙狐独立启动实验

选择 B13 和 `fki-loans-v1`。新版构建在 `rec-radio/` 中提供独立模式无线模块和 WPA，在 `rec/` 中提供核对源码。用解压包自己的 `python3 -I -B prepare.py --check` 检查配套（Linux 或 WSL 需安装 `kmod`）。按[联合候选说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-JOINT-INPUT.md)提供对应的 `--rec-guest` 和 `--rec-inputs`。不用在安装电脑重新编译无线模块或 WPA。仍需本地访客内核集合、固件、输入组件、橙狐镜像和工作盘资料。若没有 `rec-radio/radio.json`，请沿用源码装配说明。普通 Android 安装不会启用这些实验件。

**从橙狐传一份文件。** 带 `rec-files/` 的 B13 实验包提供访达助手 `rec-files/Yudi-Exchange.zip`。需使用同批文件菜单镜像，在原生 WLAN 联合装配命令中明确添加 `--rec-files`，核对 `--check-pair` 中的 `exchange` 为 `single-selection-v1`。只在橙狐选择发送或接收并滑动确认后，才允许领取这一次选择。普通启动不共享目录。镜像、启动包和助手的安装与撤回见[单文件配套](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-FILES.md#文件菜单联合装配)。实机操作仍待验证。

**原生 Wi-Fi 仍在开发。** 带 `rec-wlan/route-host.json` 的实验包可以额外配对本地 WLAN 内核集合。默认使用原来的诊断版。需要验证原生路径时，按[可选 WLAN 装配说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-JOINT-INPUT.md#可选-wlan-装配)单独生成候选，保留诊断版。新版 `route-v2` 只接受 `--variant wifi15` 构建的访客 KC。要在橙狐预先批准一个开放热点，请按[无线菜单说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-WIFI-MENU.md)组合配套，核对 `approval` 为 `one-open`。仅完成离线回放和配对，实机菜单、连接和断线恢复待验。

**一次选择文件和热点。** 只有在文件确认页看到“同时选择一个开放 Wi-Fi”时才支持。可按[联动说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-COMBINED.md)同时核对两项并滑动一次。进入桌面后仍需选网和操作文件助手。未完成实机验收。

登录桌面后可单独复制 `Yudi-Start.zip` 到 macOS，解压并双击 `Start.command`。它会显示本机时间，可打开系统设置或确认切换简体中文。再次打开可还原。它不参与安装或自动登录。

同一台平板再次装配时，已有 `local.json` 的私有配套目录可直接复用。将 `LOCAL` 指向该目录，`OUT` 设为新的输出目录，在原安装包目录执行以下命令。

```bash
python3 -IB prepare.py --rec-local "$LOCAL" --output "$OUT"
```

第一次保存时，在联合装配命令中加入 `--save-rec-local "$LOCAL"`。有原安装成功记录时，可以用 `--rec-state "$STATE"` 替代固件、工作盘和卷标识参数，详见[私有配套步骤](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-JOINT-INPUT.md#复用同一台设备的私有配套)。两种命令都只在电脑上准备文件。安装包版本或工作盘变化后请重新绑定，勿公开本机配套或把它传给另一台平板。

刷写前，在这个安装包目录执行 `python3 -IB rec/tools/boot-menu/rec-local.py --check-pair "$IMAGE" "$PREPARED"`。两个参数分别是含 `recovery.img` 的目录和与它配套的启动包目录。核对 `YUDI_REC_PAIR_OK`。其中 `shortcut` 为 `compiled` 时，表示编入了连按三次音量加请求 macOS 无障碍快捷键的入口。这个检查不接平板。

## 已安装的设备

更新运行组件请读随包的 [UPGRADE.md](UPGRADE.md)。原地升级保留工作盘，无需重传系统镜像。只想启动已选版本，在 KernelSU 或 Magisk 的 **Yudi macOS Launcher** 卡片点击「操作」。

## 自动安装入口

1. 从 [Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 的 `main` 成功记录下载 **yudi-install-kit**，解压到 Linux 空目录。使用 x86_64 Linux 或 WSL2，在包含 `yudi.py` 的目录打开 Bash。磁盘和备份放在包外。
2. 准备 Python 3.10 或更新版本、GNU coreutils、ADB、zstd、JDK 和 apksigner。WSL 优先使用 `adb.exe`，可通过环境变量 `ADB` 指定。连接多台 yudi 时加 `--serial 序列号`。
3. 确认平板开启 USB 调试并允许 ADB 使用 root。需要下载 Android 内核时运行 `python3 -B yudi.py kernel`，按[内核说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/docs/KERNEL.md)核对。安装器不会刷机。
4. 把 `disk` 改成电脑上 raw、`.zst` 或 `.gz` 盘的路径。平板空闲空间须大于解压后的盘大小加 2 GiB。

```bash
sha256sum -c SHA256SUMS
python3 -B prepare.py --check
disk="$HOME/yudi-inputs/mac.img.zst"
python3 -B yudi.py plan --disk "$disk"
```

预检会在电脑准备访客配套文件，只读检查设备并列出空间。确认检查通过、空间足够、旧访客已关机后执行下列命令。需要联网时在末尾加 `--network-dns auto`。

```bash
python3 -B yudi.py install --disk "$disk"
```

安装器复用兼容 Anland，必要时在本地签名安装。随后核对上传副本、绑定独立工作盘、安装访客组件并启动。看到 `YUDI_SHARED_FRAME` 后，解锁并用 Finder 移动、关闭窗口，确认桌面重绘。通过后再[配置启动按钮](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/docs/MAGISK.md)。

**保存安装状态。** 默认目录为 `~/.local/share/yudi-kit/current/`。自定义时请使用包外的 Linux 私有目录（权限 `0700`）。同一次安装的所有命令都加相同的 `--state 路径`。请私下备份 `identity/`、`session.json`、工作盘及其配套 keystore。

## 首次登录后匹配平板时区（可选）

用安装器启动 macOS，解锁并确认 Finder 已显示。需要让菜单栏使用安卓当前时区时，在**同一安装包和状态目录**执行一次。此命令适用于上面安装或首次启动的桌面会话。请勿与其他访客控制台操作同时执行。

```bash
python3 -B yudi.py sync-timezone
```

命令读取安卓的时区名称，例如 `Asia/Shanghai`，使用 macOS 自带的 [systemsetup](https://support.apple.com/zh-cn/guide/remote-desktop/apd95406b8d/3.10/mac/13.6) 核对支持列表。`YUDI_TIMEZONE current` 表示原本一致，`YUDI_TIMEZONE readback` 表示修改后已读回相同的名称。保留输出中的原时区，方便在「系统设置 → 通用 → 日期与时间」恢复。

它只设置本次工作盘的本地时区，不改 UTC 或硬件时钟，不随安卓在后台更新。未执行该命令的安装、启动和升级保持原样。访客未登录、时区名称不支持或安装会话已经更换时，请直接在 macOS 系统设置中选择时区。若命令中断或未收到回执，先核对实际设置。

## 安装中断怎么办

| 现象 | 下一步 |
| --- | --- |
| 传盘时 USB 断开 | 使用原设备、安装包和状态目录重跑原命令。每 256 MiB 保存一次进度，传完核对整盘 SHA-256 |
| 已进入访客安装或启动阶段，回执丢失 | 保留现场，检查 `session.json`、平板上 `工作盘路径.yudi/setup-*.log` 和 `工作盘路径.yudi/visible-ab/`。写盘状态不明时不要重新安装或强制卸载模块 |
| 桌面已显示，未收到出帧回执 | 运行 `python3 -B yudi.py status` 查询本次启动 |
| 匹配到旧版配套文件 | 按下方顺序核对 `--firmware` 和磁盘旁的文件。请勿从不同版本拼装组件 |

## 常用选项

下表中的子命令均接在 `python3 -B yudi.py` 后。

| 场景 | 子命令或选项 |
| --- | --- |
| 旧访客还在运行，先传另一张盘 | 先 `stage --disk "$disk"`。正常关闭旧访客后用同一安装包和状态目录执行 `finish` |
| 安装完成但稍后才启动 | `install --disk "$disk" --no-start`，稍后执行 `start` |
| 核对解压后的磁盘 | 加 `--raw-sha256 摘要`，使用备份清单中的原始盘摘要 |
| 选择 Anland | `--consumer 包名` 指定已安装的客户端。默认优先选有显示窗口的版本。`sign` 可单独签名和验签 |
| 启用访客联网 | 默认关闭。`--network-dns auto` 每次启动访客时读取安卓当前网络的 IPv4 DNS。用 `--network-dns 192.168.1.1` 可指定固定地址，请替换为可达的 DNS。 |
| 不连接平板，先检查装配 | 配套文件准备好后运行 `offline --disk "$disk"`，检查解压、APFS 识别、启动文件和模拟绑定 |

### 离线使用

首次执行 `plan` 或 `install` 时，安装器按需从 Apple 下载约 23.6 MB 文件，生成 `kc.bin`、`trustcache.bin` 和对应清单，核对 Actions 记录的摘要。也可提前在电脑上运行 `python3 -B yudi.py inputs`。出现 `YUDI_INPUTS_READY` 后，后续命令可加 `--offline`。

在另一台电脑安装时，可先用 `python3 -B yudi.py pack --disk "$disk" --offline` 生成配套 ZIP，输出文件必须尚不存在。安装器依次查找 `--firmware` 指定的目录或 ZIP、盘文件名后追加的 `.yudi-inputs.zip`、同级 `firmware/`。找到的文件校验失败时会停止。

启用联网后，`xnu0` 通过 DHCP 和用户态 IPv4 转发为访客提供网络，安卓的系统 DNS 和路由保持原样。`auto` 随运行组件升级保留。访客运行中换网不会自动重新发放 DNS，下次启动会重新选择。启动时若当前网络没有可用的 IPv4 DNS，网络日志会记录 `YUDI_NET_NO_DNS`，不会沿用上一次的地址。旧安装包仅保存当时的地址，需要用新版显式指定 `auto`。

### 更新启动器或联网组件，沿用已传的工作盘

仅在访客图形组件、KC 和配套文件完全相同时使用 `reuse`。先保持原访客运行，在新安装包目录指定新的状态目录和原配套包。无需联网时去掉 `--network-dns auto`。

```bash
state="$HOME/.local/share/yudi-kit/upgrade-01"
python3 -B yudi.py reuse --state "$state" --firmware "$HOME/yudi-inputs/mac.img.zst.yudi-inputs.zip" --network-dns auto
```

出现 `YUDI_REUSED_DISK` 后，保存工作，正常关闭旧访客。待 XNU 模块退出后启动。

```bash
python3 -B yudi.py start --state "$state"
```

`reuse` 只暂存新运行包，保留默认选择。启动后仍写入原工作盘，未创建快照。若提示载荷不同，改用[原地升级](UPGRADE.md)。

## 安装包内容

| 目录 | Actions 提供的内容 |
| --- | --- |
| network | 可选 xnu0 用户态 IPv4 组件和依赖声明 |
| modules | 配套 FKI 源码编出的 xnu、yudi_dma16、yudi_scanout 和接口版本清单 |
| kernel | arm64e XNU 内核、8 个编译好的驱动、离线装配与校验工具 |
| host | 自带运行库的渲染器、显示桥和共享传输组件 |
| guest/release | Metal、M2V、Vulkan loader、Turnip 的配套载荷和访客安装事务 |
| components | KernelSU / Magisk 启动模块（含 WebUI）、Anland 守护进程 |
| anland | 未签名 APK。已有兼容客户端可保留，首次安装使用自己的长期签名密钥 |

`REVISIONS.json` 记录各组件来源。带 `INPUTS.json` 的构建复用锁定的 Actions 归档。需要从同一提交重建整套组件时，在启用 Actions 的默认分支手动执行 **Run workflow**。单独的 `yudi-device-kit` 缺少内核产物。

也可用已登录的 GitHub CLI 和 [get-yudi-kit.py](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/tools/get-yudi-kit.py) 下载。执行 `python3 -B get-yudi-kit.py` 后进入 `yudi-kit`。用 `--run` 固定构建，复刻仓库可指定 `--repo 所有者/仓库 --branch 分支名`。

## 分步安装和排障

<details>
<summary>维护者手动装配流程。已用自动安装器完成的步骤请跳过。</summary>

### 1. 准备设备与独立工作盘

先完成机型和内核检查，保留原盘、keystore、运行目录和 `active.conf`。下列命令在 Linux Bash 中执行，需能直接向 ADB 传入 Linux 文件路径。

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
dev=("${ADB:-adb}" -s "$ANDROID_SERIAL")
dir=/data/local/tmp/yudi-work-01
disk=$dir/work.img
"${dev[@]}" shell "umask 077 && mkdir $dir"
"${dev[@]}" push "$work/disk.img" "$disk.partial"
test "$("${dev[@]}" shell "sha256sum $disk.partial" | cut -d' ' -f1)" = "$RAW_SHA256"
"${dev[@]}" shell "chmod 600 $disk.partial && mv -n $disk.partial $disk"
read -r inode bytes < <("${dev[@]}" shell "stat -c '%i %s' $disk" | tr -d '\r')
```

### 2. 装配与绑定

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

### 3. 暂存，保留现有启动选择

```bash
rev=$(sed -n 's/^revision=//p' "$work/prepared/candidate.conf")
sha=$(sed -n 's/^launcher_sha256=//p' "$work/prepared/candidate.conf")
archive=$work/prepared/$rev.tar.gz
digest=$(sha256sum "$archive" | cut -d' ' -f1)
"${dev[@]}" push "$archive" stage-kit.sh "$dir/"
"${dev[@]}" shell "su -c 'sh $dir/stage-kit.sh $dir $sha $digest'"
```

看到 `YUDI_KIT_STAGED` 表示已将独立目录放在平板上。该步骤不会开机、刷 boot、覆盖工作盘或改 active.conf。

### 4. 在新盘安装插件并启动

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

桌面确认可用后，按[手动装配的启动选择](https://github.com/OneFeiFan/yudi-macos-xnu/blob/main/docs/MAGISK.md#手动装配的工作盘)处理 `candidate.conf`。

</details>
