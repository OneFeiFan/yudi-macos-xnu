# 从 GitHub Actions 取得 yudi 安装包

> **实机范围**　50 GB 冷备份、匹配的 Android FKI 和已安装的 Anland 客户端已通过桌面验收。参见[实机对应安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48967619259)和[启动记录](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/CI-20261212.md#独立盘首次启动)。该包较早的说明仍提及登录故障，包内 e08f628 访客内核已包含修复。不要把它与早期预发布 boot 混用。新建 Tart 盘和全新设备仍需独立验收。

只适用于小米 Pad 6 Max 14（yudi）。先核对[设备、解锁风险和空间要求](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/INSTALL.md)。主机用 Linux 或 WSL2、更新过的 Python 3.10 以上版本和 adb。以下命令在 Bash 下执行，不需要克隆仓库、编译驱动或安装 Xcode、NDK、Rust。

## 1. 只下载一个包

登录 GitHub，在 [Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 打开 **Build yudi installation kit** 的成功记录，在底部 Artifacts 下载 **yudi-install-kit**。解压到空目录，在解压根目录执行以下命令。把本机输入、输出和备份放在包外。

```bash
sha256sum -c SHA256SUMS
python3 -B prepare.py --check
cat REVISIONS.json
```

| 目录 | Actions 提供的内容 |
| --- | --- |
| modules | 配套 FKI 源码编出的 xnu、yudi_dma16、yudi_scanout 和接口版本清单 |
| kernel | arm64e XNU 内核、8 个编译好的驱动、离线装配与校验工具 |
| host | 自带运行库的渲染器、显示桥和共享传输组件 |
| guest/release | Metal、M2V、Vulkan loader、Turnip 的配套载荷和访客安装事务 |
| components | Magisk 手动启动模块、Anland 守护进程 |
| anland | 未签名 APK。已有兼容客户端可保留，首次安装使用自己的长期签名密钥 |

单独的 `yudi-device-kit` 只是图形和应用子包，缺少两个内核任务的产物。复刻仓库时将含本工作流的分支设为默认分支并启用 Actions。选择 **Run workflow** 后六个构建任务使用同一提交，任一必需任务失败都不会发布安装包。首个候选通过 `INPUTS.json` 记录的三份同仓库归档合包，固定每份的构建号、源码提交和 ZIP 摘要。后续手动构建不依赖这些临时归档。不要把不同构建的清单和动态库混用。

## 2. 准备设备与独立工作盘

[Android 内核要求](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/yudi-upstream-20261212/docs/KERNEL.md)包含设备固件和备份步骤。Android boot 不在本包内。必须匹配 5.10.272 FKI 并导出 fki_file_sync，单看版本号不足以判断兼容性。既有预发布 boot 没有这个接口时应停下，不要强制加载模块。已运行的环境先保留原盘、工作盘、配套 keystore、整个 release 和 active.conf。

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

## 3. 装配与绑定

如果没有原始 KC，在 Linux x86_64 或 WSL2 x86_64 中先执行下列可选步骤。下载器使用锁定版本的 [DroidVM 脚本](https://github.com/Droid-VM/macOS-DroidVM/tree/524d27bf57ae92375aa39e3a81e11727c08973ff/scripts) 和 [ipsw 工具](https://github.com/blacktop/ipsw/releases/tag/v3.1.749)。只向 Apple 请求固件目录、构建清单和对应机型的 KernelCache 成员。服务器不支持分段读取时会停止。已有系统盘或 KC 的用户无需重新下载镜像。

```bash
STOCK_KC="$work/kc27-original.bin"
python3 -B kernel/get-stock-kc.py --fetch "$STOCK_KC"
```

使用自己合法取得的 macOS 27.2 26B123 vma2 原始、已解包的 KernelCache。已有缓存时用下面的命令离线校验，工具不会访问网络。没有原始 KC 时可选用本节的分段获取命令。系统盘本身无法替代它。装配工具只会生成新文件，校验 8 个驱动、原厂代码度量和云端 KC 摘要。使用已经为本次访客版本准备好的开发环境文件 `trustcache.bin` 与 `trustcache-manifest.json`，放入空的私有固件目录。固件与应用签名材料均不随公共包分发。

```bash
: "${STOCK_KC:?}" "${FW_DIR:?}"
python3 -B kernel/get-stock-kc.py "$STOCK_KC"
python3 -B kernel/assemble-kernel.py "$STOCK_KC" "$FW_DIR/kc.bin"
python3 -B prepare.py --firmware "$FW_DIR" --disk "$disk" \
  --disk-inode "$inode" --disk-bytes "$bytes" \
  --disk-image "$work/disk.img" \
  --consumer com.anland.consumer --output "$work/prepared"
```

`--disk-image` 指向本次传输用的电脑端 raw 文件。`--disk` 是平板上的独立工作盘路径。工具只读 GPT、APFS 检查点和卷元数据，不挂载镜像。它按 System 卷和配对的 Data 卷组识别启动编号，不检查系统文件是否齐全。必须先确认电脑和设备文件的 SHA-256 相同，文件大小相同不足以确认来源。

自动识别适用于本项目的单个 Apple_APFS 分区、4 KiB 容器块、单层容器对象映射和唯一 System/Data 卷组。备份没有配套 UUID 清单时可以直接使用上面的命令。其他布局请用制盘工具记录的 `--root-uuid` 和 `--boot-uuid` 替换 `--disk-image`。若 Preboot 下的启动目录名与卷组编号不同，手工模式另传 `--preboot-uuid`。遇到校验错误先检查镜像完整性。已装早期客户端时可选 `--consumer com.anland.consumer.yudisafefence`。工作盘重新复制后需要按新的 inode 绑定。

## 4. 暂存，保留现有启动选择

```bash
rev=$(sed -n 's/^revision=//p' "$work/prepared/candidate.conf")
sha=$(sed -n 's/^launcher_sha256=//p' "$work/prepared/candidate.conf")
archive=$work/prepared/$rev.tar.gz
digest=$(sha256sum "$archive" | cut -d' ' -f1)
"${dev[@]}" push "$archive" stage-kit.sh "$dir/"
"${dev[@]}" shell "su -c 'sh $dir/stage-kit.sh $dir $sha $digest'"
```

看到 `YUDI_KIT_STAGED` 表示已将独立目录放在平板上。该步骤不会开机、刷 boot、覆盖工作盘或改 active.conf。

## 5. 在新盘安装插件并启动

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
