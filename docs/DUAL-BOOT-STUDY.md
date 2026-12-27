# yudi 共用内核的双启动可行性

2026-12-27 · 已在实机通过橙狐独立启动到 Finder，并正常关机返回橙狐。初版实体屏花屏，复用双路显示配置后已在同机确认全屏正常。适用基线为小米平板 6 Max 14（yudi，2307BRPDCC），16 GB + 1 TB，HyperOS OS3.0.306.4.WMHCNXM，Android 16。其他内存容量和固件需要另行核对。

**建议保留 Android 的分区布局和硬件驱动，给同一份 Linux 内核提供两种启动配置。** 正常开机默认进入 Android，不为 XNU 留出大块物理内存。选择 macOS 时才启用 FKI 内存配置，启动精简宿主，从现有 `/data` 文件启动 XNU。切换模式需要重启。两种模式可以共用同一个 Linux `Image`，macOS 仍运行自己的 XNU 内核。

## 共用内核的下一步（2026-12-27）

[分段内存实验](FKI-EXTENTS.md#从-actions-构建配套实验包)允许两个模式都从无固定预留的 Linux 启动。Android 模式不加载访客。选择 macOS 后，等宿主能访问工作盘、显示服务和 KGSL，再按当时的空闲页申请 XNU 内存，保持四个虚拟核。GPU 可以借用访客的部分空闲页。正常停止并解除所有引用后才把各段交还 Linux。借页归还给 XNU 和整段归还给 Linux 是两个时点。

## 在橙狐内独立启动

本方案复用同一个 Linux 内核、原分区和正常的数据解锁流程。按电源键仍进入 Android。手动进入橙狐、解锁主用户、在重启菜单选择「macOS · 独立启动」并滑动确认，才在本次恢复环境启动 XNU。无需等 Android 桌面启动，也不会写入下次开机请求。暂时没有每次开机自动显示的选择屏。

```text
普通开机 → 原有 Android
恢复组合键 → OrangeFox → 解锁 /data → 独立启动
  → 核对工作盘、B13、内存和设备 → 橙狐交出触摸与 DRM master
  → 原生显示程序就绪 → FKI 分段内存、XNU 与 B13 → 共享帧 → KMS 面板
  → 确认客体已停机并释放磁盘 → 橙狐重新接管面板和触摸
```

**使用条件。** 先按[分段内存说明](FKI-EXTENTS.md)准备匹配的内核、模块、KC、B13 和已安装的独立工作盘。运行目录 `/data/adb/yudi-macos` 要用同版[绑定器](../tools/device-launch/bind-candidate.py)生成，当前版本必须支持 `--check recovery`。保留原盘、恢复备份和可用的系统入口。原来的 `mem=8G` 固定预留内核不能用于这条路径。16 GB 机型已验证动态内存申请和正常退出。8 GB 和 12 GB 的预算仅做过离线验证。

**还依赖什么。** 继续使用恢复环境的 init、属性、解密和认证、挂载、输入、供电、温控及厂商驱动。原生消费者直接接现有 Anland 协议，不启动 Anland APK、SurfaceFlinger、Android 桌面或联网辅助进程。显示仍由 B13 的 M2V 与 Turnip 完成，[原生显示程序](../tools/boot-native/README.md)只负责两个扫描缓冲、围栏、面板和输入。单独的 Turnip 直连实验没有装进此套件。音频、网络、触控手势和电源管理尚未完整适配。

### 独立启动实机记录

* Android 默认启动。保留原内核和 ramdisk，只移除固定预留参数。Linux `MemTotal` 从 7,910,856 KiB 增至 15,881,200 KiB。原有分区、文件加密和恢复盘保持不变。
* 橙狐独立模式。在已解密的 `/data` 上使用专用工作盘副本，四个虚拟核，首轮实际分配 8,320 MiB，退出后 Linux `MemAvailable` 恢复至约 13.9 GiB。379 个新帧均为 `shared,1,0`。这仅覆盖开机、窗口和关机。
* 实体屏验收。原 60 Hz 单平面版本能够读回完整桌面和计算器，实体屏却只有局部显示，DSI 反复出现欠载。返回橙狐后画面恢复。橙狐实际使用面板首选 120 Hz 和两张 1440×1800 图层。显示修正版保留 60 Hz 生产端，按面板首选时序分左右两路读取同一帧。在独立会话中临时加载显示修正件后，实屏已恢复正常。记录了 816 张连续共享新帧和 243 次空闲复用，DSI 新增欠载为零。启动后约 15.2 秒有首张共享帧，约 17.7 秒收到对应阶段的 KMS 回执。两个时间都从启动器记录的起点算起，差值不能用来估计单帧延迟。两项一起修改，无法单独归因于某一项。详见[原生显示与读帧](../tools/boot-native/README.md)。
* 触摸。菜单先收起重启浮层，再打开滑动确认页。原生显示下，NVT 触摸沿用全屏 270° 换算，不能用传感器数值范围推断方向。检查时应当用真实手指点几个已知位置，单纯注入预先计算的坐标会漏掉物理方向错误。
* 远端构建。[安装包 52102497014](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/52102497014) 的 106 项文件校验均通过。该包不含本机私有配套、磁盘、Android 启动镜像及完整橙狐。实机使用下文的本地配套，不能把两者混为同一批验证。

### 离线安装包与实机交接

这套本地候选只适用于上述 16 GB 设备。`boot-no-reserve.img` 是去掉固定预留参数的 Linux 启动镜像，`recovery.img` 只含橙狐与精简宿主。两者用途不同。`yudi-install-kit.zip` 是电脑端安装器，不能直接刷入分区。`PRIVATE.yudi-inputs.zip` 仅供本机使用，内含对应的八驱动 KC 和开发配套，不放到公共仓库。四个文件须来自同一交付目录。`OFFLINE-ORIGINS.json` 记录源码树、编译批次与复用件。这里的版本号是本地 Git 树的标识，没有对应的 Actions 运行号。

在交付目录先按以下步骤核对。`DISK` 为本地 26B123 原始恢复盘路径，`STATE` 为包外新建的私有状态目录。原盘旁边可能已有同名旧配套，必须显式指定本轮的 `--firmware`。离线检查只在临时目录生成预览，不使用预览中的路径或 inode 启动。

```bash
sha256sum --strict --check SHA256SUMS
unzip -q yudi-install-kit.zip -d kit
python3 -B kit/yudi.py offline --offline --disk "$DISK" \
    --firmware "$PWD/PRIVATE.yudi-inputs.zip" --state "$STATE"
```

**上机顺序**

1. 先确认机型、槽位、固件、解锁及救援入口。保存当前启动分区和恢复入口的可回滚副本。对照 `OFFLINE-ORIGINS.json` 中的 `vendor_sample_sha256`。现场版本不同就用[厂商模块检查](../tools/boot-menu/check-vendor.py)检查实际 vendor_boot，不刷入历史样本。
2. 验证普通 Android 无固定预留，三项 FKI 预留参数为零，实际 kernel、KGSL、DMA 堆和触摸可用。复用设备上已核对的独立工作副本和配套密钥。只对新的测试副本做安装和绑定，不能将原盘、备份盘或硬链接作为工作盘。已有设备副本时不要直接运行会上传完整镜像的 `install`。
3. 绑定要使用设备端真实 inode、大小和卷 UUID。必须有本版访客安装回执，保留旧的启动选择。当前橙狐读取 `/data/adb/yudi-macos/active.conf`。单纯 `stage` 或 `install --no-start` 都不会选中它。正常的 `yudi.py select` 需要先确认 Android 宿主下对应的 Finder，不能拿离线回执代替。确认实际选择、停机和配套摘要后再进入橙狐。
4. 橙狐内正常解密主用户，执行 `sh /system/bin/yudi-recovery.sh check`。看到 `YUDI_RECOVERY_CHECKED` 才从菜单独立启动。核对实际首帧、触摸、画面、共享单拷贝、关机和归还。失败时保留首个故障和工作盘，不强卸载。不要以模拟器成功加载动态库替代 Adreno 实测。

**复现边界**　[组装工具](../tools/boot-menu/offline-kit.py)面向这一批已经留存的编译输出。命令行 `--help` 列出必需的输入。它从指定 Git 树导出源码、核对 FKI 构建来源、复用经核对的 arm64e 插件及未变化的 Actions 组件，按[固定版本](../tools/prepare-turnip-libs.py)装入三个 ARM64 库和许可证。它重建并核对私有开发配套和 KC，验证最终 ZIP、[运行库动态加载](../tools/boot-menu/check-runtime.py)、厂商符号和真实磁盘的 APFS 布局。构建需要本机存档、私有固件和磁盘，尚未在远程独立重建整套候选。请勿上传开发配套、恢复盘、厂商镜像或本地状态目录。

### 准备构建输入

只准备补丁和运行文件时，在主仓根目录执行本节命令。若要生成镜像，直接看[完整构建](#隔离构建完整-recovery)。`FOX16` 是本地 OrangeFox 16 源码根目录，三个 Git 仓库须含下表版本。无需改动现有检出，脚本按提交读取文件，先验证 5 个设备补丁的结果，再检验菜单、中文覆盖和运行文件。Linux 需要 Python 3.10+、Git、`gcc-aarch64-linux-gnu`、`libc6-dev-arm64-cross` 和 `libdrm-dev`。

| 相对路径 | 公开基线 |
| --- | --- |
| `bootable/recovery` | [0f7831d](https://gitlab.com/OrangeFox/bootable/Recovery/-/tree/0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2) |
| `system/vold` | [953de96](https://gitlab.com/OrangeFox/system/vold/-/tree/953de9608eb78380b3c4e39e801c2bc0af7dbddc) |
| `device/xiaomi/yudi` | [ea948e1](https://github.com/OneFeiFan/device_xiaomi_yudi/tree/ea948e195f842f20c39ee0cc8a1327058ae668b7) |

```bash
set -e
mkdir -p out
export YUDI_FOX_SOURCE="$FOX16/bootable/recovery"
kit="$PWD/out/fox-native"
python3 -B tools/boot-menu/recovery-kit.py --fox "$YUDI_FOX_SOURCE" \
    --device "$FOX16/device/xiaomi/yudi" --vold "$FOX16/system/vold" --output "$kit"
(cd "$kit" && sha256sum -c SHA256SUMS)
python3 -B -m unittest discover -s tests -p 'test_fox_*.py' -v
```

可加 `--vendor-modules "$VENDOR_BOOT_ROOT/lib/modules"` 只读检查 `modules.load.recovery`、`modules.dep` 和模块文件。清单需有 KGSL、DRM、DMA 堆及依赖。清单不能证明内核 ABI 匹配或模块已成功加载，工具不会复制厂商模块。

**上述生成物是补丁和 ramdisk 输入，不能直接刷写。** 设备树有自己的中文资源覆盖，`yudi-device-menu.patch` 和 `yudi-orangefox-once.patch` 必须同时使用。独立启动不依赖实验 Magisk ZIP。

### 隔离构建完整 Recovery

准备符合[设备树说明](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/docs/building.md)的 OrangeFox 16 源码树。对照 [fox16.refs](../tools/boot-menu/fox16.refs) 准备另外 414 个项目，基于 [OrangeFox 清单 64cf55f](https://gitlab.com/OrangeFox/Manifest/-/tree/64cf55fbad23f7b4677fc0b9ed6bc6e2e2cd8628)，包含 [振动 HAL 7636b28](https://github.com/LineageOS/android_vendor_qcom_opensource_vibrator/tree/7636b284f04d59024e48d1480bf822cadd3005f6)。`fox-inputs.py` 校验路径和版本，如有变化会给出不同的项目。已跟踪普通文件的修改从指定提交另取一份，只在构建视图覆盖。新增、删除或类型不符的已跟踪文件会阻止准备。它不会清理外部目录，也不排除外部未跟踪内容，请使用干净的依赖树。

还需要 Linux 用户命名空间、允许 `userxattr` 的 OverlayFS、`util-linux`、`lz4` 和 `cpio`。构建使用本机 AOSP 依赖，内存和空间开销较大。用普通用户在主仓根目录执行，避免同时编译内核。

```bash
set -e
work=out/recovery-build
bash tools/boot-menu/build-recovery.sh prepare "$FOX16" "$work"
bash tools/boot-menu/build-recovery.sh build "$FOX16" "$work"
bash tools/boot-menu/build-recovery.sh verify "$FOX16" "$work"
```

1. `prepare` 使用全新目录，生成套件，按固定提交提取 recovery、vold 和设备树，应用五个设备补丁以及本仓两份补丁，安装五个文件并记录输入。外部检出中已打过的同名补丁不会重复应用。不需要另行运行上一节的命令。
2. `build` 在私有挂载空间内只读挂入这三份输入，底层源码不改，生成文件留在 `$work`。默认使用两核、低优先级和 `-j2` 构建 `adbd recoveryimage`。在 8 核 16 线程的构建机上，可用 `YUDI_FOX_JOBS=12 bash tools/boot-menu/build-recovery.sh build "$FOX16" "$work"` 替换上面的构建命令。大于 2 时保留调用方可用的 CPU 集合。Soong 会清空启动环境，脚本仅在私有视图内为图生成器注入 `GOGC=25` 和 `GOMEMLIMIT=2688MiB`。这是 Go 的软预算，不能代替进程组的物理内存上限。中断后若输入完全一致可继续同一目录。改代码请新建目录并重新准备。
3. `verify` 读取 `$work/objects/target/product/yudi/recovery.img`，检查尺寸、v4 头、无内置内核、LZ4 和 AVB 尾部。用设备树指定的测试密钥核对 AVB 签名，再解包实际 ramdisk，核对命令、交接符号、语言资源、运行文件权限与摘要。测试密钥验签不能证明引导加载程序接受这份镜像。不能以构建输入代替实际镜像。此步骤只用于本地刚生成的文件，不刷写平板，也不验证真机启动。

**资源与构建结果。** 2026-12-27 在 16 GB Windows 主机的 WSL 中，第一次限制 3.25 GiB 物理内存、10 GiB 交换空间的构建在生成 Ninja 文件时触发 OOM。只减少并行任务不能解决 Soong 构建图的内存需求。使用下面的补丁后，成功的一轮在依赖分析期间取消了进程组 3.5 GiB 的软目标，Ninja 使用 `-j12`。编译组常驻内存峰值约 13.1 GiB，交换峰值约 10.7 GiB，两个峰值出现在不同时间。两轮资源配置不同，不能把成功完全归因于补丁。

完成 24,877 项任务，生成 100 MiB 的 `OrangeFox-R12.0-Unofficial-yudi.img`。该次产物 SHA-256 为 `3e2f3551a8ae2f7a41ca27b5605bca57ce243218c65ee5fd6436092c6b90a13b`。原始镜像、命名镜像和 ZIP 内的 `recovery.img` 摘要一致。构建时间戳等会影响不同批次的摘要。可用 `unzip -t "$zip"` 检查 ZIP，再用 `unzip -p "$zip" recovery.img | sha256sum` 与同批次镜像对照。新版 `YUDI_FOX_JOBS` 开关在生成这批产物后加入，已单独检查参数传递。

### 只替换原生显示程序和菜单

已有上面 SHA-256 为 `3e2f3551…` 的完整构建目录时，可复用其 `mkbootfs`、LZ4 和 ramdisk。`FOX16` 指向固定的 OrangeFox 16 源码树，`ORIGINAL_BUILD` 指向含 `kit/` 和 `objects/` 的原构建目录，目标目录必须尚不存在。

```sh
bash tools/boot-menu/repack-panel.sh "$FOX16" "$ORIGINAL_BUILD" out/panel-update
(cd out/panel-update && sha256sum --strict -c SHA256SUMS)
```

此命令只生成镜像。它校验原镜像与原始 ramdisk 是否一致，重放菜单补丁、交叉编译显示程序，保留原开发用 AVB 测试密钥及版本设置，最后重新解包比对。原始构建不匹配、需要更改橙狐主体或设备树时应走完整构建。请保留已验证的恢复路径。

本批离线组装固定使用双路显示和触摸修正版，`recovery.img` 的 SHA-256 是 `03f118d5eb341c40fd7a7b26129b8f7395713244d8ec9240c4ad6d8ac3f5844b`。上面旧版镜像仅作为增量构建输入。重新构建整树时，请重新检查实际输入、镜像和版本记录，不能仅修改摘要以跳过校验。

[构建补丁](../tools/boot-menu/blueprint-lowmem.patch)只作用于固定版本的 Blueprint 临时副本。校验任务从 1,000 个并发工作协程降到最多 2 个，在开始输出前完成校验。非增量构建在校验通过后释放本次比较数据，增量构建保留这些数据。主文件和 10 个普通分片各自的写缓冲由 16 MiB 降至 128 KiB。两种实现对 6,000 个测试模块的 11 份输出逐字节相同，错误样本仍会被拒绝。此结果不代表已测得整树峰值降幅。

用源码树自带的 Go 工具链做离线对照，不编译整套 Android。若已有构建被中断，保留原始日志和配套输入。不要拿中断生成的分片直接运行 Ninja，按上述流程重新生成完整规则。

```bash
bash tests/test_fox_blueprint.sh "$FOX16"
```

### 启动和退出边界

* [入口](../tools/boot-menu/orangefox.patch)仅允许手动、空闲、主用户已解密的主界面。OTA、队列未清、升级中、已有访客或待处理的 `.fox-next` 会挡住独立启动。预检是 `sh /system/bin/yudi-recovery.sh check`。只在检查通过后让出屏幕，原生程序通过 KMS TEST_ONLY 且 socket 就绪后才允许启动。
* [前台会话](../tools/boot-menu/yudi-recovery.sh)使用 `zero-diag-recovery-` 前缀。证据在工作盘旁的 `<disk>.yudi/visible-ab/`。`YUDI_NATIVE_READY` 表示可以握手，`YUDI_NATIVE_FLIP` 包含初始化和空闲翻转。`YUDI_RECOVERY_PRESENTED` 还要求[共享帧检查](../tools/boot-menu/frames.sh)得到当前会话两张不同的有围栏共享帧和匹配的显示桥序号。显示端须在对应共享帧的发送时间之后完成一次同步 KMS 提交。两端使用 `CLOCK_BOOTTIME`，旧清屏记录不能单独满足条件。后续提交可能是心跳，仍需现场核对实际像素、桌面交互与单拷贝。
* 同时按下两枚音量键请求正常关机。若显示进程丢失，保留访客，记录 `YUDI_RECOVERY_LOST_DISPLAY`。在本次恢复环境已获授权的 root 终端可执行 `touch /tmp/yudi-recovery-live/stop` 请求同一停机流程。无明确停机回执时禁止强退访客、卸载正在使用的盘或自动重启。完成回收后才恢复橙狐。原来的采集器在一小时或 64 MiB 后退出。请用新版安装包重新绑定工作盘。恢复环境将普通内核日志限制在 64 MiB，继续等待本次启动标记和关机回执。采集脚本按独立会话启动，退出时按身份清理本轮采集子进程，避免继续持有启动锁。普通 Android 入口保持原样。
* [流程测试](../tests/test_fox_recovery.py)使用模拟设备、访客和帧数据。[显示测试](../tests/test_boot_native.sh)用真实生产端和模拟 KMS。还缺整机解密、KGSL、内存借还、实际面板、桌面交互、温控、停机和原系统返回验证。通过后再跑[组合压力验收](DEVICE-20261212.md)。

## 橙狐一次性启动实验

**从现有 Recovery 组合键进入橙狐，解锁数据，在重启菜单选择「macOS · 仅检查」或「macOS · 启动一次」，滑动确认。** 返回或主页均取消。橙狐只读取当前选择并写入一条请求，随后按普通 System 重启。Android 起来后仍需正常解锁主用户。不会在每次冷启动时显示选择页。未改分区、未格式化数据、未切换槽位，也未引入新的引导程序。

| 阶段 | 实现和失败处理 |
| --- | --- |
| 橙狐 | [写入器](../tools/boot-menu/yudi-once.hpp)只接受已挂载的私有运行目录和启用的实验模块。将操作、时间、槽位、当前启动器 SHA-256 写入临时文件，落盘后重命名为 `.fox-next`。不传递命令、密码或任意磁盘路径。系统菜单原有动作保留 |
| Android | [实验模块](../tools/boot-menu/service.sh)通过 [Magisk late_start 服务脚本](https://topjohnwu.github.io/Magisk/guides.html#boot-scripts)接手。无请求立即退出。有请求先移入私有目录消费，再做验证。若请求早于当前时间超过 300 秒、来自未来、系统运行超过 300 秒、槽位变化、显式特殊启动模式、升级未结束或已有访客，直接结束 |
| 最小宿主条件 | [host.sh](../tools/boot-menu/host.sh)等主用户处于前台且 `RUNNING_UNLOCKED`，核对 activity、package、window、input、display、power、thermalservice、SurfaceFlinger、KGSL 和系统 DMA 堆。使用 [Android 16 的用户状态命令](https://android.googlesource.com/platform/frameworks/base/+/android-16.0.0_r1/services/core/java/com/android/server/am/ActivityManagerShellCommand.java#2780)。凭据数据可访问与当前屏幕是否锁定是两个状态 |
| 只读预检 | 复用选择锁和原启动器。只接受重新绑定的分段 B13 包。`--check host` 要同时通过文件校验、八核在线、无固定预留、桌面内存预算、工作盘身份、KC 和模块配对检查。核对绑定的 Anland 包已安装。预检在写工作盘状态目录和加载模块之前结束 |
| 一次启动 | 交接前再次检查解锁、设备、服务和时限。启动一次才调用原 `launch.sh --start`，交给原有启动锁、采集、显示和回收流程。无自动重试。`/data/adb/yudi-macos/.fox-result` 保留最近一次请求结果，`checked` 表示通过预检，`shared` 表示本次会话已收到不同的共享帧。桌面仍需独立验收 |

[设备的 Android 16 init 源码](https://android.googlesource.com/platform/system/core/+/1e08a1374a2ebebd1ae828e44a53535f12c30258/init/property_service.cpp#1353)在未提供 `ro.boot.mode` 时将 `ro.bootmode` 设为 `unknown`。仅此缺省情况额外等 `sys.boot_completed=1`。明确的充电、恢复、安全模式均不启动。实际设备的属性值仍需上线确认。

**如何确认本次启动已经出帧**

* 使用同版本的实验模块与新绑定的分段包。检查阶段必须返回 `YUDI_FOX_SESSION=zero-diag-fox-<本次开机 ID>`。仅本次启动向原桌面入口传递此会话名，手动启动及安装器的会话名不变。
* 启动器返回后核对当前工作盘、固件、开机 ID、加载模块、B13 宿主、已映射的 M2V 库和显示桥。关联进程号、进程启动时间与命令路径，拒绝沿用旧日志。已有挂起或退出标记时不报告成功。
* 以两秒间隔观察至多 60 次。显示桥须报告 `source=shared`、`snapshot=0`、`host_uploads=0`，呈现序号须在本次 CSV 中对应一帧有围栏的单拷贝画面，且之前还有不同序号、时间更早的同类帧。成功留下 `YUDI_SHARED_FRAME` 和 `step=shared status=0`。这能证明本次启动开始上屏，不能证明 Finder 可交互、每一帧都正确或 GPU 新路径已启用。
* 遇到 `step=identity` 先检查目录、模块和进程，`step=frames` 则查看同一会话的帧记录、显示桥和启动采集。取证不足只报告未确认，不注入触摸，不自动重试或重启。锁屏静置不要求持续产帧。

**这两项兼容入口仍依赖完整 Android。** 按上述条件判断何时可以接管窗口，不依赖固定开机延迟。当前依旧启动原厂 Android，未停用系统服务或应用，也没有实测内存节省。保留 [FBE 的正常解锁](https://source.android.com/docs/security/features/encryption/file-based)、显示、输入、温控和电源依赖。下文列出了之后进一步裁减所需的条件。

### 离线构建和复现

使用本仓库和含 [OrangeFox 固定提交](https://gitlab.com/OrangeFox/bootable/Recovery/-/tree/0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2) 的 Git 目录。`FOX16` 指向已有的 Android 16 源码根目录。需要 Linux、Python 3、Git、C++14、flock 和常规命令行工具。输出目录必须是新目录。

```sh
mkdir -p out
export YUDI_FOX_SOURCE="$FOX16/bootable/recovery"
python3 -B tools/boot-menu/prepare.py --fox "$YUDI_FOX_SOURCE" --output out/fox-once
(cd out/fox-once && sha256sum -c SHA256SUMS)
python3 -B -m unittest discover -s tests -p test_fox_boot.py -v
```

[打包脚本](../tools/boot-menu/prepare.py)从公开基线的固定 Git 对象提取 11 个文件，在临时目录验证完整补丁和两种语言。生成 `yudi-orangefox-once.patch` 和 `yudi-macos-fox-experimental.zip`。补丁需要在与[设备树](https://github.com/OneFeiFan/device_xiaomi_yudi/tree/ea948e195f842f20c39ee0cc8a1327058ae668b7)匹配的临时 Recovery 构建输入中应用。ZIP 与手动模块同 ID，二选一。仅安装这个 ZIP 无法使用独立启动，仍需前述 Recovery 组件。实验件不放进默认安装器或发布渠道。两件均不含设备镜像或工作盘。

可选的 `bash tools/boot-menu/check-action.sh "$FOX16" out/fox-action.o` 只以低优先级调用一次 Clang，核对 Android 头文件和整个菜单动作源文件。依赖版本见[脚本](../tools/boot-menu/check-action.sh)。无关的 OZIP 功能传空宏，输出仅供编译检查，禁止打进镜像。普通复现不需要整树构建。

[离线用例](../tests/test_fox_boot.py)编译实际写入器，在设定 `YUDI_FOX_SOURCE` 时还从已打补丁的文件提取重启函数。实际运行模块入口、选择校验、生成的分段 B13 脚本和桌面启动脚本的流程控制。替代 Recovery UI、时钟、Android 服务、设备节点、内核加载和各工作进程，模拟产生的帧记录不代表真机画面。覆盖取消模拟、换槽、主用户未解锁、服务缺失、升级、损坏的选择或工作盘、内存不匹配、重复消费与启动失败。还覆盖缺省启动模式、错盘、错库、进程号复用、退出、旧日志、单帧、无帧、序号不一致和上传回退。

### 上线后的顺序与恢复

1. 保留原 recovery、手动模块与已验证工作盘。先确认完整橙狐镜像能启动、能解锁数据，普通系统入口和救援入口都正常。实验模块安装后无请求时应保持 Android。
2. 先选仅检查。观察私有结果文件、设备实际启动属性、SELinux 文件标签、时钟和服务状态。确认没有加载 XNU、没有工作盘写入。该功能不适用于带 `mem=8G` 等固定预留的原内核。
3. 预检通过再选启动一次。核对实际加载、工作盘、桌面、共享单拷贝和退出回收。设备异常时保留首故障。GPU 直连是独立候选，不能由本菜单绕过验收切换到它。
4. 已消费的请求不会重试。若系统未启动到模块接手，未消费的记录在有效期内仍可能被下一次同槽启动读到。取消时只移除私有运行目录的 `.fox-next`，或禁用实验模块并恢复手动模块。无需清空工作盘。

## 已有依据

| 问题 | 查到的事实 | 还需确认 |
| --- | --- | --- |
| 需要给 macOS 分区吗 | [安装器](../tools/installer/yudi.py)已把 APFS 工作盘放在 `/data/local/tmp/yudi-kit-…/work.img`。运行记录、固件和工作盘旁的 `.yudi` 目录也要保留 | 新宿主在相同加密策略下何时能打开整套文件 |
| 两个启动环境能用同一个内核吗 | 核对了 yudi 的 v4 镜像头。原厂 recovery 的 `kernel_size=0`。[本机 OrangeFox 设备树](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/README.md)记录了共用 boot 内核、触摸和凭据解锁的实测结果 | 原厂引导能否在保留正常 recovery 的同时，将第三种选择足够早地传给 Linux |
| 为什么关闭 macOS 后内存仍少 | [实机基线](KERNEL.md)的 `boot.img` 摘要前缀为 `0b868ade`，内核为 `958a83d6`。其启动头带 `mem=8G` 和 FKI 参数，Android 约见 7.54 GiB。预发布 pre.2 是另一份构建 | 同一份带 FKI 的 Linux 在无预留配置下的实际 `MemTotal` 与正常版本差值 |
| 哪些能力可沿用 | [B13](GPU-B13.md) 通过宿主 Turnip 和 KGSL 使用 Adreno，显示桥把新帧单拷贝给 Anland | 精简环境里厂商服务、显示、电源和休眠能否一起正常运行 |

不需要重分区或格式化 `userdata` 的前提是继续沿用当前可启动、自定义内核已获准运行的设备及其加密环境。首次[解锁引导加载程序](https://source.android.com/docs/core/architecture/bootloader/locking_unlocking)通常会清除数据。保留 AVB、原厂恢复途径、充电模式及 [A/B 更新与回退](https://source.android.com/docs/core/ota/ab)，不把槽位当系统选择器。保留与固件及槽位配套的启动镜像和独立工作盘备份。挂载失败时停止，不触发格式化或自动修复。

## 历史对照方案（固定内存预留）

同一份内核可以搭配不同的命令行。先将“同一个 Image 能按两种配置运行”和“谁把选择传给 Image”分开证明。

```text
开机
  ├─ 原有恢复、充电、更新和故障回退入口照常工作
  └─ 本次选择，超时默认 Android
       ├─ Android → 同一 Linux，正常内存图 → 完整 HyperOS
       └─ macOS   → 同一 Linux，启用 FKI 预留 → 精简 Android
                   → 按原系统策略挂载 /data → B13、显示和输入就绪
                   → XNU 独占工作盘 → macOS 桌面
```

**固定预留方案需要在 Linux 分配物理内存前传入本次选择。** Android 配置去掉项目附加的 `mem=8G` 和 FKI 物理预留，保留固件、驱动等正常保留区。禁止启动访客和备用连续分配路径。内置 FKI 还会初始化每核栈、hostcall 和网络设备，若要消除这部分常驻开销，也要按模式控制初始化。FKI 的虚拟地址窗口不等于物理内存占用。

macOS 配置先沿用本机已验证的内存边界和 [4 个虚拟核、6000 MiB 的启动参数](../tools/device-launch/boot-probe.sh)。7424 MiB 预留内含 1024 MiB 旧共享区，剩余 6400 MiB 要容纳访客内存、内核映像和启动数据。[XNU 装载器](../source/xnulinux/xnu-ko/xnu_main.c)仍申请整块连续物理内存。B13 支持用离散页映射 GPU 缓冲，两者用途不同。宿主也需要内存给 KGSL、系统 DMA 堆和显示。精简后先测宿主峰值，再讨论重新划分。

在固定的 [5.10 内核](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/arch/arm64/kernel/setup.c#L322-L350)中，`parse_early_param()` 和 [`arm64_memblock_init()`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/arch/arm64/mm/init.c#L384-L391) 在 [`setup_boot_config()`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/init/main.c#L841-L843) 之前执行。普通 [Android bootconfig](https://source.android.com/docs/core/architecture/bootloader/implementing-bootconfig) 属性、OrangeFox 界面、Magisk 按钮都来不及改变本轮 `mem=`。选择后重启也需要一个内核早期可见、仅本次生效的信号。当前没有证据表明 yudi 原厂引导提供任意菜单传参，不能假定 `androidboot.mode` 就能承担这个任务。

**备选为同一启动包，在精简界面做一次选择。** 如果没有可用的早期信号，可以研究让 Linux 看见完整内存，在早期暂留一段仍有页描述符的 RAM。菜单选 Android 就把这段页完整交还 Linux，选 macOS 才交给 FKI。这样 Android 运行时能拿回内存，但开机初期有暂留。

- 内核已有 [`fki_mapped_carve`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_main.c#L439-L477) 和[设备树预留入口](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/of/fdt.c#L600-L605)。这条路径要求候选区完整位于可映射的 RAM 内。不能直接复用 `mem=8G` 排除掉的地址范围。
- **还缺安全归还机制。** 现有 `fki_contig_free()` 只让预留区可供 FKI 再次使用。菜单确定前须禁止共享区注册、映射和 DMA 借用。归还前核对每页归属、引用、映射和保留状态，归还后核对分区页计数与可用量，并永久封住本次启动的访客入口。不可在两种所有权之间来回切换。
- 候选区冲突时拒启访客。若已无法证明归还安全，走已知正常启动配置恢复，不强行释放。现有内核未启用 kexec，运行中临时向 CMA 索取数 GiB 连续页也无法保证成功。

[一加方案](https://github.com/yzddmr6/onepluspad-2pro-macos)的启动菜单与[同机型裸机项目](https://github.com/a414339491-source/xiaomi-pad6max-macos)的面板、按键资料可作参考。保留 Android 的启动与存储布局，避开额外 ESP、裸分区系统盘和两个系统同时接管同一显示控制器。

## CPU 与渲染分工

**这是一份设计，未切换设备配置。** 同一套 FKI 内核按启动模式决定是否运行访客。8、12、16 GiB 只影响内存预算。先保留四个虚拟核，避免把改变 CPU 数量、分段内存与更换图形后端的效果混在一起。

| 模式 | CPU 上运行什么 | 生命周期 |
| --- | --- | --- |
| Android | 由 Linux 正常调度全部在线核。不开 XNU、B13 渲染进程和借页服务 | 从启动到关机都不占用访客执行线程。内置 FKI 的初始化开销另计 |
| macOS | XNU 运行应用、WindowServer 和 Metal 前端。Linux 保留存储、输入、中断、KGSL、合成显示及必要驱动服务 | 解锁数据卷并确认显示、GPU 就绪后再启动 XNU。停机时逆序释放，保留围栏和映射直至完成 |

### CPU 执行和让核

[启动器](../tools/device-launch/boot-probe.sh)传入 `cpus=4 cpu_first=4`。[XNU 装载器](../source/xnulinux/xnu-ko/xnu_main.c)把访客 CPU 0–3 映射到 Linux CPU 4–7。XNU 在这些核上执行 ARM64 指令。进入访客的一段时间内 Linux 不能任意抢占它；[FKI](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_main.c)在空闲、让核和部分宿主调用期间给 Linux 调度机会。CPU 0–3 可持续处理宿主工作，宿主线程也可以使用 4–7 的空档。现有配置没有把后四核划为访客独占。

* 先保留启动时的物理核映射。每个 CPU 的 MPIDR、保存区、定时器、跨核唤醒及退出都要一致。运行时只调整可调度的宿主工作，避免迁移已启动的 XNU 核。
* 把存储、输入、显示服务和 GPU 提交的可运行时间分开看。不要把宿主整个进程树锁到小核，也不要让等围栏、回收或日志的线程挡住命令消费。复用[现有解码调度提示](GPU-B13.md#四核解码调度与偏移更新实验)，只在有数据积压时评估它的作用。调度提示不提供独占时间。
* 保留现有 [XNU 系统调用与唤醒优化](../source/xnulinux/xnu-patches/0019-linux64-cheaper-system-calls-and-wakeups.patch)。没有新增常驻调度守护进程。宿主与访客各自管理线程，不把普通应用计算交给 Android 解释执行。

### 优先删除的 CPU 工作

[一加 TurnipMetal](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/main/docs/METAL.md)直接用 Turnip 录制命令并有自己的着色器编译路径。它的 XNU 直接控制 Adreno 830。yudi 仍由 Android 的 KGSL 持有硬件，同一设备只能有一方管理 GPU 地址空间和复位。移植目标是缩短 CPU 上的命令录制过程，不能直接照搬该项目的硬件队列或性能数据。

1. **先合并同一批绘制的处理。** [访客](../source/xnulinux/gpu/xnu-m2v-remote/client.c)已经写共享环，[宿主](../source/xnulinux/gpu/xnu-m2v-remote/server.c)已经能把连续的异步绘制交给 `yudi_host_render_v1`。普通绘制没有逐条经过 [FKI 控制调用](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_hostcall.c)。保留现有环、会话、对象归属和提交边界。先研究将同一连续批次直接录入 Turnip，删去宿主再次构造 Metal 对象和通用 M2V 重放的工作。用完整渲染通道作为切换单位，避免一次绘制混用两套资源跟踪。
2. **先限定可替代范围。** 用同一着色器、顶点缓冲、纹理、偏移更新和目标图做对照。须证明当前 Adreno、Mesa 和 KGSL 支持所需的管线、同步及内存导入。没有可复用的着色器编译路径时继续使用已知后端。禁止已提交后再重放，也不把两套后端长期串接。只有实际绕过 M2V 的计数和等价像素都成立，才能记录为删掉一层。
3. **减少两边互等。** 前端可以准备下一批时，宿主提交上一批，GPU 执行更早的一批。按资源依赖和原有顺序约束推进。读回、跨进程可见性、队列依赖与最后一次使用仍需确切完成证明。沿用[借页和回收](FKI-EXTENTS.md#运行时借页实验)的双重条件。借页计时器不参与逐帧提交，控制调用仍只负责建立会话、映射等操作。
4. **再决定要不要让出大核。** 同一轮对齐访客发布批次、宿主可运行与实际获得 CPU、录制结束、KGSL 提交与完成、显示交付时间。前一批仍在录制时优先精简录制。只有线程已经可运行却长期等不到核，才单独试验核心分工。直接改为 `cpu_first=3` 会同时把访客启动核移到 3 号，现有设备树又把各核都标为性能核，不能据此单独判断让出 7 号核的收益。

### 验收与恢复

设备上线先核对七件产物的摘要和配套关系，确认实际加载的 KC、模块与宿主程序，再跑借页与退出用例。CPU 和 GPU 调整只做独立候选。保留相同四核、输入与共享单拷贝，先对照像素和资源生存期，再按[实机约定](DEVICE-20261212.md)跑组合负载。已有同条件基线直接复用。报告每帧录制 CPU 时间、等待调度时间、跨系统请求、GPU 任务和实际交付间隔的中位数与 P95。只有同一时间轴才能判断重叠，不能相加各线程的等待时长。覆盖恢复、异常退出和正常关机，出现首个严重故障后停载保全证据。恢复时按配套摘要切回整组，避免混装。

## 完整 Android 兼容入口的服务依赖

以下依赖用于保留 Anland APK 的兼容方案，独立入口的依赖见文首。在 macOS 模式下只启动需要的服务和前台窗口，避免更改正常 Android 用户的默认桌面、应用启用状态或数据。下表是启动依赖和建议保留项，精确到每个厂商服务仍需实机验证。

| 部分 | 首版保留 | 可后移的工作 |
| --- | --- | --- |
| 基本系统 | init、ueventd、属性服务、SELinux、Binder 及对应服务管理器，匹配的 vendor、vendor_dlkm、固件和模块 | 最小化厂商服务前先记录真实依赖，不混用其他 ROM 的组件 |
| 存储和认证 | UFS、F2FS、fs_mgr、vold、metadata、TEE、qseecomd、Keymaster/KeyMint。保留 Gatekeeper、keystore2 和正常凭据入口 | 确认所有文件的实际加密类别后，再判断能否在解锁前启动 |
| 电源和输入 | ADSP 及固件、电池、充电、温控、调频、休眠唤醒、亮度、看门狗、按键，`nt36532_touch`、`xiaomi_touch` 和触摸固件 | 先保留 Android 输入和坐标变换，后续再评估原生输入 |
| GPU 和显示 | KGSL、Adreno 固件、IOMMU、DMA-BUF、系统 DMA 堆、显示 HAL、分配器、SurfaceFlinger、HWC 和同步围栏 | 保留现有缓冲所有权和共享单拷贝。无需先重写面板或 GPU 驱动 |
| 当前窗口 | Zygote、system_server 的包管理、活动、窗口和输入服务，Anland APK，首版保留 SystemUI 与锁屏 | 先不进入普通桌面，不启动无关应用。后续用原生显示消费者接替 Activity，再评估移除 Java 框架 |
| 本项目 | FKI、xnu.ko、yudi_dma16、yudi_scanout、访客 KC 及配套文件、xm2v-hostcall、M2V、Turnip、display-bridge、运行时库、启动与异常采集 | 相机、定位、蓝牙、媒体应用、云同步、联网和音频均可后接。调试期保留受控的 ADB 恢复通道 |

[启动器](../tools/device-launch/start.sh)用 `am start` 拉起 Anland，并通过 `dumpsys SurfaceFlinger` 等待其 SurfaceView。即便[宿主渲染](../tools/device-launch/host-runtime.sh)可自行启动，[显示桥](../tools/device-launch/bridge-runtime.sh)仍依赖消费者。[已有原生消费者代码](../source/anland/0002-android-consumer-acquire-fence.patch)可复用缓冲和围栏处理。要去掉 Java 框架，下一步是让原生进程直接创建图层、接收输入、处理旋转和屏幕休眠后的重建，沿用 SurfaceFlinger/HWC。只替换窗口所有者，不再增加一层画面转发。参见 [Android 图形架构](https://source.android.com/docs/core/graphics/architecture)。

[本机 OrangeFox 资料](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/docs/features.md)提供触摸、ADSP 和认证依赖。系统的 `/data` 是启用 [FBE](https://source.android.com/docs/security/features/encryption/file-based) 和[元数据加密](https://source.android.com/docs/security/features/encryption/metadata)的 F2FS。设备加密文件可在设备密钥就绪后读取，凭据加密文件仍需正常解锁。实际检查需覆盖工作盘、状态目录、`/data/adb/yudi-macos`、运行库和 Anland 应用数据，不能单凭路径推断。只向 XNU 提供绑定的工作盘，禁止并发写入或把整个 Android 数据分区交给访客。

## 固定预留备选方案的验证顺序

1. **先证明内存能切换。** 离线生成两份只在启动参数上有预期差异的候选包，比对内核摘要、配套模块、最终命令行与内存边界。确认 yudi 可用的安全临时启动和恢复方式后，再核对两种模式的物理内存图、`MemTotal`、FKI 预留和设备节点。此步不用打开工作盘。
2. **确定菜单位置。** 核实引导程序实际交给内核的早期信息。能在内存初始化前选择就用首选路线。否则先用小范围留页验证一次性归还、默认 Android、故障回退和真实 recovery 的可达性，再决定是否扩大预留。
3. **验证精简宿主。** 先用同加密策略的无敏感测试文件确认访问时机，再检查原有消费者、输入、充电和显示。接入工作盘时验证唯一持有者、关机刷盘和再次进入 Android。只有显示路径发生变更时才进入相应的渲染验收流程。

已完成第一步的镜像生成和文件核对。引导程序传参、设备实际内存图和启动结果尚未验证。没有改动设备、分区、加密策略或工作盘。

## 复现同一内核的两种配置

使用 Linux、Python 3.10 或更新版本。选择一份已核对的 16 GB FKI 启动镜像，公开输入可从 [pre.2 发布页](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2)取得。实机基线由设备持有人单独保留。一次只选一份输入，两个版本不可混用。

```bash
python3 -B tools/yudi_boot_profiles.py build "$BASE_BOOT" out/boot-pair
python3 -B tools/yudi_boot_profiles.py verify out/boot-pair
(cd out/boot-pair && sha256sum -c SHA256SUMS)
python3 -B -m unittest discover -s tests -p test_yudi_boot_profiles.py
```

[生成器](../tools/yudi_boot_profiles.py)只识别下表列出的完整输入摘要，输出目录必须不存在。两份文件均为 Android v4、192 MiB 的稀疏文件。`macos.img` 与输入逐字节一致，`android.img` 仅将启动头中的 73 字节内存参数置空。该字段在已知配套中没有其他参数。两份镜像保留同一个内核、ramdisk、版本字段和分区尾部。`profiles.json` 和 `SHA256SUMS` 记录完整摘要。

| 基准 | macOS 模式 boot | Android 模式 boot | 同一内核 | 同一 ramdisk |
| --- | --- | --- | --- | --- |
| 2026-12-12 实机配套 | `0b868ade` | `4a478ef8` | `958a83d6` | `9dee0f04` |
| 公开预发布 pre.2 | `57fbe974` | `0d650a79` | `46dc5ca9` | `9dee0f04` |

表中为 SHA-256 前八位。两组之间的内核不同。两组输入的 4096 字节 `boot_signature` 区均为零，工具原样保留，没有认证或签名步骤。校验文件相同不能证明设备引导链会接受。**不能将两个文件分别刷入 A/B 槽。** 两种配置用于选型和后续临时启动验证，尚未接入安装器。Android 模式仍含 FKI 代码，当前启动器也未加模式互锁，验证期间不要在该模式点击模块启动访客。

[独立核对工具](../tools/check_yudi_boot_pair.py)使用 [AOSP unpack_bootimg.py](https://android.googlesource.com/platform/system/tools/mkbootimg/+/808ecd09666ffe0ff5800f02af693abce56eb395/unpack_bootimg.py)，固定版本 `808ecd09666ffe0ff5800f02af693abce56eb395`。用 `UNPACK` 指定该文件。只验证生成的两份 boot 时可省略末尾两个选项。附加镜像必须是同一固件的本地副本。

```bash
python3 -B tools/check_yudi_boot_pair.py out/boot-pair "$UNPACK" \
  --vendor-boot "$VENDOR_BOOT" --recovery "$RECOVERY"
```

本轮额外核对的 yudi 原厂样本为 `vendor_boot`（`ad1ef06e`）和 `recovery`（`0f76fd4d`）。recovery 无内核，命令行为空。两个头部及随包 vendor bootconfig 中未发现重复的 `mem=` 或 FKI 参数。这些样本无法反映引导程序运行时追加的参数或实际设备树。

## 历史对照：仅在 recovery 预留内存

**优先验证普通开机进 Android，按原有 Recovery 组合键打开橙狐菜单。** [AOSP 的独立 A/B recovery 设计](https://source.android.com/docs/core/architecture/partitions/generic-boot)允许合入 recovery 命令行。若 yudi 也这样做，普通 boot 使用无预留配置，仅 recovery 启动携带 macOS 配置。无需在每次选择时刷写 boot 或切换槽位。

| 环节 | 源码依据与操作边界 |
| --- | --- |
| 构建 | [yudi 设备树](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/BoardConfig.mk)排除 recovery 内核。[橙狐构建规则](https://gitlab.com/OrangeFox/build/make/-/blob/1bffc0092f671d6fc2bd3604c56ccc30856ce4a6/core/Makefile#L2787)因此跳过一般内核参数，仍会传递 `BOARD_RECOVERY_MKBOOTIMG_ARGS`。若独立设置该变量，要保留原有 v4、系统版本和补丁日期参数 |
| 菜单 | 复用 [FoxUiEngine 的 XML 页面](https://gitlab.com/OrangeFox/bootable/Recovery/-/blob/0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2/gui/theme/portrait_hdpi/pages/reboot.xml)和触摸。保留原恢复入口，区分快速启动、OTA、救援和用户主动选择。普通 Android 用既有重启操作 |
| 启动 macOS | [橙狐的重启分派](https://gitlab.com/OrangeFox/bootable/Recovery/-/blob/0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2/twrp.cpp#L375)会把未知目标当普通系统重启。不能只加一个 `reboot macos` 按钮。需要在已确认预留的当前内核里，将显示和输入独占权交给精简宿主。现成橙狐没有 Anland 所需的 Java 窗口环境 |

离线验证用了 AOSP 同版 `mkbootimg.py`，输入为 23 字节的占位 ramdisk，不含内核。用原版本参数分别构建空命令行和 `yudi_menu_probe=1` 两份模拟 recovery。解包确认内核大小均为零，ramdisk 相同，仅头部 17 字节不同。没有改写真实 recovery。

**关键取舍**是此方案进入普通 recovery 也会预留内存，而且正常开机不弹菜单。若需要每次开机都显示菜单且正常 recovery 完全不受影响，应复用橙狐界面组件，在早期用户空间走前述“暂留后一次性归还”方案。

若恢复这条对照路线，先验证无副作用的标记能否出现在 recovery 的 `/proc/cmdline`，并核对普通启动无此标记。仅出现在 `/proc/bootconfig` 或属性中不足以证明可传递早期内存参数。保留可用救援入口是前提。未证实前不在 recovery 中加入实际内存限制。
