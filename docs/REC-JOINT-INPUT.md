# 配对橙狐、输入桥和 macOS 驱动

这是独立启动的离线开发候选，尚未刷入平板。橙狐、Linux 输入桥和 macOS 驱动已按同一套输入协议构建，保留无线扫描与网卡地址诊断。**日常使用请保留已验收的整套版本。** 默认安装不会打开实验，单独替换橙狐界面、显示桥或内核集合都不足以启用它。

## 准备同一批输入

在主仓根目录用普通 Linux 用户操作。准备本地 B13 FKI loans 套件和同一工作盘的安装记录。原盘、工作盘、厂商固件和系统内核集合（KC）都不随源码分发。下面的命令不访问平板。所有输出都用新目录。

1. 先查看 `$KIT/rec-radio/radio.json`。有这个文件的新版 B13 + `fki-loans-v1` 包已经带有配套无线模块和 WPA，不需要在安装电脑编译它们。按[无线实验](DUAL-BOOT-STUDY.md#从源码复现无线实验)准备 `out/rec-scan/guest`，作为无线诊断对照。仅在没有内置无线包或要从源码对照时，才另建 `out/rec-scan/{modules,station}`。这一步需要的 macOS 原始 KC 和头文件仍须本地准备。
2. 按[手写笔](REC-STYLUS.md#与无线诊断合用)准备 `PEN_LINK` 和 `out/rec-scan/paired`，保留链接目录内的 `XnuInput.o` 和 `evidence.json`，其中包含源码、编译选项及对象摘要。联合 KC 只更换对照中的 XnuInput。
3. 按[宿主桥](REC-INPUT-BRIDGE.md)准备固定 Anland 检出 `ANLAND_REPO` 和 Vulkan 头文件根目录 `VULKAN_INCLUDE`。设置 `KIT`、`FW` 和[工作盘绑定变量](DUAL-BOOT-STUDY.md#独立启动时自动加载无线)。跨设备不能照抄工作盘标识。

## 生成配套镜像

先构建宿主桥。`B` 是本次输出的父目录，后续选择一种橙狐构建路径即可。

```bash
set -euo pipefail
M=tools/boot-menu
B=out/rec-joint
mkdir "$B"
python3 -B "$M/build-input-bridge.py" "$KIT" "$ANLAND_REPO" "$VULKAN_INCLUDE" "$B/bridge"
```

### 新构建或已有本机产出的联合镜像

按[完整构建](DUAL-BOOT-STUDY.md#隔离构建完整-recovery)准备固定的 `FOX16` 依赖。`prepare-idle` 和 `export-joint` 要使用同一套源码和文件。若已在另一台电脑用相同输入编出联合镜像，可用 `LOCAL_IMG` 指向这份可信的本地镜像，省去本机重编。不要用来源不明的镜像，测试密钥是公开的。

```bash
W="$B/full"
YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 bash "$M/build-recovery.sh" prepare-idle "$FOX16" "$W"
if [[ -n ${LOCAL_IMG:-} ]]; then
  bash "$M/build-recovery.sh" export-joint "$FOX16" "$W" "$LOCAL_IMG"
else
  bash "$M/build-recovery.sh" build "$FOX16" "$W"
  bash "$M/build-recovery.sh" export-joint "$FOX16" "$W"
fi
test ! -e "$B/image" && test ! -L "$B/image" || exit 1
mv -T "$W/image" "$B/image"
```

`export-joint` 验证 AVB、实际解包结果、准备阶段的文件摘要和三个菜单资源，生成 `image/`。打包前会重新打开复制出的镜像，对照 11 个文件和覆盖文件清单。失败时不发布新的配套目录。这里已从独立准备的输入和本地真实镜像导出并核对结果。完整重编仍需另行验证。

### 复用原始 Ninja 对象增量构建

下列增量命令只适用于保留了原始路径、源码、对象、工具及 `inputs` 的完整构建。要求原始镜像摘要为 `3e2f3551a8ae2f7a41ca27b5605bca57ce243218c65ee5fd6436092c6b90a13b`。`FOX16` 指向固定源码树，`ORIGINAL_BUILD` 指向该次构建目录。只有镜像文件时无法走这条捷径。普通新构建请使用上一节，不能改掉摘要检查来替代。

```bash
s="$ORIGINAL_BUILD/inputs"
YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 python3 -B "$M/recovery-kit.py" \
  --fox "$s/bootable/recovery" --device "$s/device/xiaomi/yudi" --vold "$s/system/vold" \
  --idle-mtp --output "$B/input-kit"
bash "$M/relink-mtp.sh" "$FOX16" "$ORIGINAL_BUILD" "$B/history-link" --history "$B/input-kit"
YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 bash "$M/repack-panel.sh" \
  "$FOX16" "$ORIGINAL_BUILD" "$B/image" --history "$B/history-link"
(cd "$B/image" && sha256sum --strict -c SHA256SUMS)
```

`--history` 重新链接带[本地启动记录](REC-OFFLINE-RECOVERY.md)的橙狐主程序，在单独的可写层完成。解包核对主程序、原生输入程序、启动、选择、存储、加载、停机和帧记录六个脚本，以及重启菜单和中英文资源。AVB 校验使用开发测试密钥，设备是否接受仍需实机确认。

### 带机身快捷键的提示页

无实体键盘的实验版需在生成镜像时同时设置 `YUDI_REC_ACCESSIBILITY=1 YUDI_REC_KEYBOARD=1 YUDI_REC_PEN=1`。启动页会显示[登录与退出提示](REC-KEYBOARD.md#没有实体键盘时登录和输入中文)，无需在桌面上叠加新窗口。新版安装器兼容旧版无提示镜像。旧版安装器会拒绝带新菜单的镜像，请用同版本的核对源码和启动包重新配套。

## 生成专用启动包

### 新版安装包

将 `KIT` 指向解压后的目录。在 Linux 或 WSL 中准备 Python 3、binutils 和 kmod（用到 `modinfo` 与 `modprobe --show-modversions`，不会加载模块）。核对 `rec-radio/radio.json` 和 `rec/tools/boot-menu/input-pair.py` 都存在。用包内的 `prepare.py` 可在没有本项目源码的目录中完成下面的装配。请先备齐前面列出的桥、镜像、两个 KC 目录、手写笔链接产物、固件及本机工作盘参数。

```bash
python3 -I -B "$KIT/prepare.py" --check
python3 -I -B "$KIT/prepare.py" --firmware "$FW" --output "$B/prepared" \
  --disk "$WORK" --disk-inode "$INO" --disk-bytes "$BYTES" --consumer "$APP" \
  --root-uuid "$ROOT_UUID" --boot-uuid "$BOOT_UUID" --preboot-uuid "$PREBOOT_UUID" \
  --rec-guest out/rec-scan/paired \
  --rec-inputs "$B/bridge" "$B/image" "$PEN_LINK" out/rec-scan/guest
```

`--check` 校验安装包，包括内置无线组件和模块导入。它不会检查尚未传入的私人配套。`--rec-guest` 才会选用内置无线，禁止和 `--network-dns`、`--recovery-wifi` 或 `--rec-scan-pair` 混用。只验证无线诊断时，使用 `--rec-guest out/rec-scan/guest` 并去掉 `--rec-inputs`，这不会产生联合输入配套。缺文件或校验失败时保留既有启动项，重新解压同一批次的完整包。

### 复用同一台设备的私有配套

以下步骤适用于已经用安装器成功启动过 B13 的同一工作盘，能省掉手工查找卷标识和重复整理多个编译目录。它不会下载或读取 macOS 磁盘镜像。首次安装仍需按[安装说明](INSTALL.md)完成本机准备。

**第一次保存。** 用 Linux 用户私有目录。`STATE` 指向这次安装器的原始状态目录，内含 `session.json`、`prepared/candidate.conf`、对应的 `kit-*.tar.gz` 和 `firmware/`。前面构建的 `B`、`PEN_LINK`、`KIT` 沿用原值。旧启动包只用于读取和核对工作盘、应用和卷的标识。程序不执行旧脚本，不从旧归档取二进制。仍需与原安装匹配的本地固件，若另存请加 `--firmware "$FW"`。

```bash
umask 077
LOCAL="$HOME/.local/share/yudi/rec-01"
mkdir -p "$(dirname "$LOCAL")"
python3 -IB "$KIT/prepare.py" --rec-state "$STATE" \
  --rec-guest out/rec-scan/paired \
  --rec-inputs "$B/bridge" "$B/image" "$PEN_LINK" out/rec-scan/guest \
  --save-rec-local "$LOCAL" --output "$B/first"
```

没有完整原始记录时，沿用上一节显式指定工作盘等参数的联合装配命令并加 `--save-rec-local "$LOCAL"`。两种方法都需要新的 `LOCAL` 目录，不能放进安装包或装配输出。程序先按固定清单复制本地输入，再用这些副本装配。通过全部检查后才保存私有目录，本次实测约 445 MiB。目录含本机固件、内核、笔与无线的对照文件、桥、橙狐镜像及工作盘标识，不含工作盘、会话日志或账户口令。请放在可信的 Linux 文件系统，权限保持 0700，和原安装包一起备份，切勿上传。

**以后再次装配。** 可以搬移整份私有目录。保持原安装包不变，在任意目录指定两个路径即可。无需保留旧编译树来执行这条命令。

```bash
python3 -IB "$KIT/prepare.py" --rec-local "$LOCAL" --output "$B/next"
(cd "$B/next" && sh recovery.sh check)
```

校验覆盖安装包清单、私有配套和实际装配过程。摘要用于识别混版或意外损坏，不能证明来源可信。不要混用其他工作盘参数。重建工作盘、刷入其他配套或更换下载版本后，重新核对并建立新目录。启动时仍会检查设备上实际工作盘的标识。上述命令不会刷写、选择启动项或覆盖旧版。发生错误时保留原安装、备份和上一次成功的配套，直接停用新输出。

### 刷入前确认镜像和启动包配对

在 Linux 或 WSL 上检查两份本地文件。`IMAGE` 指向包含 `recovery.img` 和清单的目录，`PREPARED` 指向同一轮生成的 `prepared/`。使用可信安装包自带的检查器。旧版没有 `--check-pair` 时，可在当前源码根目录改用 `tools/boot-menu/rec-local.py`，无需替换旧安装包内的文件。

```bash
python3 -IB "$KIT/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$PREPARED"
```

成功显示 `YUDI_REC_PAIR_OK`。程序逐项核对归档内文件及清单，读取镜像中的 11 个关键文件，确认启动包绑定的恢复镜像、输入桥和访客 KC。`shortcut` 为 `compiled` 表示编入了[机身音量加三按入口](REC-KEYBOARD.md#没有实体键盘时登录和输入中文)，`absent` 表示未编入。建议对准备切换和准备恢复的两套输入分别检查。不要把上一轮的启动包配给新镜像，即便两次使用了同一工作盘。

此检查不会执行待检查包里的程序，也不连接设备。它验证本地文件的一致性，不能鉴定下载来源、设备实际加载版本、实时工作盘或登录界面响应。保留可信原始摘要，实机仍需完成现有启动检查。

### 对照源码构建或沿用本地编译目录

从仓库根目录使用原有命令。保留 `modules/build.*/xnulinux/xnu-ko/scan-abi.h`、WPA 编译目录及各自的实际输出。两种方式任选一种，不要覆盖已有输出。

```bash
python3 -B tools/prepare-kit.py --kit "$KIT" --firmware "$FW" --output "$B/prepared" \
  --disk "$WORK" --disk-inode "$INO" --disk-bytes "$BYTES" --consumer "$APP" \
  --root-uuid "$ROOT_UUID" --boot-uuid "$BOOT_UUID" --preboot-uuid "$PREBOOT_UUID" \
  --recovery-wifi out/rec-scan/station \
  --rec-scan-pair out/rec-scan/paired out/rec-scan/modules \
  --rec-inputs "$B/bridge" "$B/image" "$PEN_LINK" out/rec-scan/guest
```

`--rec-inputs` 的四个参数均为目录。工具核对镜像内 11 个文件、六个宿主库、实际 ELF 导入、笔协议、KC 各驱动及内核模块。`REC-INPUT.json` 记录联合身份，`REC-INPUT.sha256` 用于核对正在使用的橙狐。两者都进入启动包校验清单。无线实验不会注册[原生 Wi-Fi 控制器](REC-WIFI-LIFECYCLE.md)。[音频接收用例](REC-CONFERENCING.md)也没有启用声卡。

## 无需 Android 模块的本地操作

`prepared/` 现在附带本批次的 `stage-kit.sh`、`select-kit.sh` 和 `recovery.sh`。这是**私有工作盘专用**目录，不要上传。先在电脑进入目录执行 `sh recovery.sh check`，核对配置、脚本和归档。实机窗口再把目录完整传到可信的本机私有位置。保留原活动套件、可读的历史镜像和工作盘备份。

以下操作只在已解密且访客已正常停机的 yudi 橙狐终端逐项执行。脚本调用橙狐自带的 `yudi-launch.sh`，无需启动 Android，不会代替你刷写镜像或重启。

| 操作 | 作用 |
| --- | --- |
| `sh recovery.sh` | 默认只检查传输完整性 |
| `sh recovery.sh stage` | 暂存完整包，保持原默认项。增量包仍用下方的专用工具 |
| `sh recovery.sh select` | 配套检查通过后选择新版本。工作盘路径、图形档、系统版本、应用载荷和信任缓存须与上版一致 |
| `sh recovery.sh restore` | 只恢复上一次选择。恢复目标需要匹配正在运行的橙狐。若旧包需要旧镜像，先恢复对应镜像 |

切换和恢复都使用相同的启动锁。若中途退出，核对现有选择、旧记录和启动状态后，可重试对应命令。遇到 `YUDI_REC_SELECTION_CONFLICT` 时停止，检查是否混用了不同工作盘或盘内组件。不要编辑选择或删除旧记录。这里模拟了进程中断，未验证真实断电、磁盘损坏和实机 USB。

## 离线演练和恢复

`PREVIOUS` 指向同一工作盘上次已验收版本的本地目录，必须同时含 `candidate.conf` 和对应的完整 `kit-*.tar.gz`。仅使用本机已核实的归档。用例会解包并执行其中的校验脚本。

```bash
YUDI_REC_COMBINED="$B" YUDI_REC_PREVIOUS="$PREVIOUS" YUDI_REC_KIT="$KIT" \
  python3 -B tests/test_fox_input_pair.py -v
```

没有私有件时，直接运行 `python3 -B tests/test_fox_input_pair.py -v`，覆盖归档解析、启动条件、控制脚本、旧对象拒绝和选择恢复。完整演练在临时目录使用实际增量生成器、暂存和选择脚本，替代了设备路径、root 身份、系统属性、内核及宿主检查。它检验的是切换中断时的文件状态，未模拟存储设备断电。

* 暂存使用 `tools/device-launch/stage-kit.sh`。裸 `--check` 仅核对归档。只有配套橙狐内的 `--check recovery` 通过后才可实际启动，普通 Android 入口会拒绝该包。
* 在硬件窗口，先保留原恢复镜像、启动包与选择记录。使用主仓同版的 `tools/installer/select-kit.sh`，旧包中的同名脚本不具备新预检。访客须正常退出。若有待处理的 Android 启动或升级，先处理该事务。`select` 传入新包 `candidate.conf` 中的完整启动器摘要。遇到 `YUDI_REC_INPUT_MISMATCH` 时保留活动版本，核对 11 个文件，勿删除清单。
* 如果已保存回退记录但切换中断，先确认活动项仍与记录一致，再以同一摘要重试。已切换且需要恢复时，在访客停机后用 `select-kit.sh restore` 加同一个新包摘要。它只恢复默认选择。变更过的橙狐镜像和盘内应用需分别按其对应的恢复记录处理。

## 联合构建记录

本批 `kit-9495dc740886701c` 使用原生程序 `715592f2`、宿主桥 `83499d8e`、新键盘和笔对象 `6f69db11`、无线状态与地址模块 `2f70ba16`、联合 KC `5a3f332a`。同一工作盘基线复用 68 项，更换 11 项。完整包 85,870,957 字节，增量 19,209,593 字节。无 Android 模块的离线回放中，切换时在发布前中断，恢复时在发布后中断，重试后原配置逐字节相同。归档不包含独立的 USB 音频实验。

### 上批对照

2026 年 12 月 28 日，100 MiB v4 镜像 `0018fae9…` 不含内核，橙狐程序 `0a4097dd…`，输入程序 `715592f2…`，宿主桥 `48f3d3b2…`，联合 KC `a18db168…`。以 `kit-fc7d82eb21000b64` 为基线，`kit-e40aae26401f73e8` 复用 68 项，11 项变化。完整归档 85,862,466 字节，增量 19,204,783 字节。错配与访客忙碌均保留原选择，模拟切换中断后能重新选择并逐字节恢复原配置。

未验证的项目包括新镜像启动、断线后在屏查看记录、键盘和笔的真实事件、网络切换、画面正确性以及共享单拷贝。上一版实机结果不能替代本次验证。

## 无线配套的构建与离线检查

选择 [Build yudi installation kit](../.github/workflows/install-kit.yml) 的 `b13`、`fki-loans-v1`。这份源码的工作流在同一轮 FKI 构建中额外生成独立模式的 `xnu.ko`，再用同次 ARM64 网络任务的库交叉编译 WPA 和 REC 网络进程。[导出工具](../tools/boot-menu/rec-radio.py)在编译端比对补丁重放后的宿主源码、实际头文件、模块和站点输入。提取模块、18 个运行文件、许可说明与校验记录，放入最终安装包的 `rec-radio/`。无需将中间构建目录放在用户电脑上。下载后执行 `--check` 仍会检查基础模块、来源、导出表、导入版本和内存配置。使用可信的同批构建，摘要只能检验内容一致性。

开发者如已持有本地编译目录，可以单独核对导出，不会修改原包。`R` 必须是新目录。

```bash
R=out/rec-radio-export
mkdir "$R"
python3 -B "$M/rec-radio.py" host out/rec-scan/modules "$KIT/modules" "$R/host"
python3 -B "$M/rec-radio.py" pair "$R/host" out/rec-scan/station "$KIT" "$R/rec-radio"
```

独立导出目录供对照。不要把它复制进已封包的下载目录，否则会破坏原包清单。安装包由 [install-kit.sh](../.github/scripts/install-kit.sh) 在生成完整摘要前装配。不得公开工作盘、个人网络配置、系统 KC、固件及 `prepared/`。实际发布时还需随第三方组件履行相应许可和源码交付要求。

本地验证用已核对的 B13 基础件和新编译的两套无线组件，在临时目录运行安装脚本涉及本次变更的步骤。归档 81 个文件的解包内容、路径、类型、权限和属主均与相同输入的源码装配一致。控制脚本分别核对各自压缩包的摘要。另核对未选 REC 时仍使用原生模块和原始固件，不携带 REC 运行文件。可对实际解压包执行 `YUDI_INSTALLER_DIR="$KIT" python3 -B tests/test_fox_packaged.py -v`，覆盖误混版本、篡改、漏件、链接和意外网络配置。尚未在 GitHub 运行新版工作流或验证实机。

## 可选 WLAN 装配

本节面向开发者。需要 26B123、B13、`fki-loans-v1`、带 `rec-wlan/route-host.json` 的安装包和已经通过检查的联合输入。先按上文生成并保留诊断版启动包和 `LOCAL`。改用新版安装包时，须用同一设备的原安装记录重新生成 `LOCAL`。请勿修改旧配套的摘要。

新版 `route-v2` 使用 [WIFI-15 的启动重试版](REC-WIFI-LIFECYCLE.md#wifi-15导出延迟匹配的访客-kc)。按该节以 `--variant wifi15` 构建，再将生成的 `G15` 作为 `ROUTE` 目录，内含 `kc.bin` 和 `route.json`。这两个文件只留在本机。工作流负责编译无线宿主组件，没有提供 Apple 系统内核。新编译的访客候选和既有锁定记录不一致时，先核对内核清单、输入驱动和网络对象，重新评审兼容性。第 16 个保留槽存在实现差异，真实调度仍待验证。

`IMAGE` 是保存诊断版时使用的同一橙狐镜像目录。`NEXT` 选一个不存在的路径。

```bash
umask 077
NEXT=out/rec-joint/wlan
python3 -IB "$KIT/prepare.py" --check
python3 -IB "$KIT/prepare.py" --rec-local "$LOCAL" --rec-wlan "$ROUTE" --output "$NEXT"
python3 -IB "$KIT/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$NEXT"
```

也可以在上文使用 `--rec-guest` 和 `--rec-inputs` 的完整装配命令中追加 `--rec-wlan "$ROUTE"`，同时指定新输出目录。每次装配都需要显式选择原生路径。`LOCAL` 仅保存基础配套。检查结果 `YUDI_REC_PAIR_OK` 中 `wifi` 应为 `route-v2`，基础包为 `diagnostic`。两者都不证明已经联网。准备命令不会切换活动项，也不会打开无线或保存热点。

安装器先校验完整诊断版，再在临时目录内换入配套访客 KC、`xnu.ko`、`wpa_supplicant`、`xnu-net` 和 3 个站点脚本，同时更新身份回执和启动校验。屏幕、触控、按键、笔、图形运行库、工作盘、固件和橙狐保持原配套。缺件、错版或校验失败时保留原启动项。实机切换前必须保留已验收的橙狐和对应启动包。恢复方法见[离线演练和恢复](#离线演练和恢复)。

首次开机没有预先批准的热点时，可选[本机批准一个开放热点](REC-WIFI-MENU.md#组合安装与恢复)。此组合需要带无线入口和文件菜单的橙狐、`--rec-files`、`--rec-wlan` 及同一批次的 `rec-wlan/`。保留旧版安装器、旧版镜像和对应的启动包。原 `route-v1` 使用 WIFI-11，不能把旧 KC 与新无线程序混用。

### 开发端复核

[模块工作流](../.github/workflows/fki-modules.yml)在生成 `rec-host` 后运行下列第一条 Python 命令。安装工作流把同轮模块交给[安装脚本](../.github/scripts/install-kit.sh)，在装入 `rec-radio` 后、计算总摘要前运行第二条。`BUILD` 是原扫描模块构建目录，`ACK` 是准备好的内核输出，`MODULES` 为同次 FKI 导出。`STATION` 包含完整站点构建，`STAGING` 为尚未封包的安装树。请使用全新路径，保留下载包原件。

```bash
W=tools/boot-menu/rec-wlan.py
python3 -IB "$W" module "$BUILD" "$ACK" "$MODULES" "$HOST" out/rec-wlan-module
python3 -IB "$W" pair out/rec-wlan-module "$STATION" "$STAGING" "$STAGING/rec-wlan"
```

模块投影对 C 源码使用路径映射。LLVM 14 汇编器会保留临时绝对路径，因此只对 `world.S` 省略 DWARF。这里比较的是同一内核构建、相同工具链和相同输入下的产物。控制文件和压缩包可能有不同时间戳。

以相同橙狐、同一联合配套的两个启动包做离线比较。`PREVIOUS` 指向诊断版启动包目录。`YUDI_REC_COMBINED` 指向含 `image/` 及 `prepared/` 的新目录，后者是原生候选。

```bash
YUDI_INSTALLER_DIR="$KIT" YUDI_REC_PREVIOUS="$PREVIOUS" YUDI_REC_WLAN="$NEXT" \
  python3 -IB tests/test_fox_packaged.py -v
YUDI_REC_COMBINED="$COMBINED" YUDI_REC_PREVIOUS="$PREVIOUS" \
  python3 -IB tests/test_fox_input_pair.py -v Pair.test_local_update
```

首个测试只允许上述四个运行文件、回执和启动脚本中的两项摘要变化。第二个测试在临时目录模拟增量、拒绝忙碌与错配、切换中断和恢复。真机上仍需检查开机、系统菜单、热点搜索与切换、DHCP、默认路由、域名解析、离网和退出后的恢复。
