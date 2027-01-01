# yudi macOS 当前架构与维护入口

接手时先看用户正在做的事，按需要运行 `python3 -IB tools/verify.py status`。它从[组件清单](../manifests/components.json)读取现行入口、依赖、替代关系和退出条件。旧日志只证明当时的版本。当前实机状态以该会话加载的组件及现场回执为准。

## 按项目和仓库接手

先看任务属于哪个系统，再在对应工作区核对根目录、分支、提交和本地修改。日常只进入要改的仓，不要求其他仓在线、干净或跟随提交。下表路径相对主仓的上级目录。

| macOS 范围 | 工作区和分支 | 维护内容 |
|---|---|---|
| `main`（默认） | `yudi-macos-xnu` · `codex/gpu-b13-source` | 访客、驱动、宿主接口、运行包、集成配方及组件清单。沿用历史分支名，现行图形入口见下文。 |
| `kernel` | `yudi-gki/kernel-rec` · `codex/yudi-fki-rec` | FKI 源码、FIT 回执、ACK 导出和可选修复。独占内存的构建入口为 `patches/rec-exclusive/build.sh`。`patches/fixes/` 只供选择，默认构建读取 `source/`。 |
| `fox` | `yudi-orangefox/device-yudi-native` · `codex/yudi-macos` | 设备树、原镜像补丁、ramdisk、子模块及版本记录。用 `macos/choice/repack.py` 从原版镜像生成选择页版。原菜单保留用于重建与回退。 |

**Android 单独开发。** 内核使用 `pad6max`，橙狐使用设备仓的 `main`。沿用各自项目的检查、证据与同步范围。主仓同名的 `main` 保持原用途。不要在现有工作区切到另一项目、暂存对方修改、清理对方文件或套用本项目验收。共享修复确有复用价值时，在原记录标明来源提交、适用条件和目标分支。需要时再按目标项目独立移植和验证。不能根据一边退役或通过测试推断另一边也可删除或免测。

**按需查询。** 从主仓运行以下命令。`--repo kernel` 可换成 `--repo fox`。路径不同时使用 `--kernel` 或 `--fox` 指向相应工作区。工具只在本机读取 Git，错分支只报错，不自动检出。外仓的组件规则取自主仓本地清单，提交范围和文件取自选中的仓。

~~~sh
python3 -IB tools/verify.py plan --repo kernel
python3 -IB tools/verify.py sync --repo fox --base '@{upstream}' --rev HEAD
python3 -IB tools/verify.py status --repo all
~~~

只有跨仓排障或交接时才需要 `--repo all`，支持 `status` 和工作区 `plan`。单仓检查列出可能受影响的主仓组件，不会触发主仓用例。缺仓或分支不对时，汇总保留其余仓的结果。`sync` 每次选一个仓并确认实际同步起点。内核和橙狐只核对登记入口、退役项、版本或补丁清单、变化路径和可识别的删除引用，公开范围与许可另核。

**版本分开看。** `HEAD` 是开发提交，本地上游记录仅反映最近一次已知的远端状态。橙狐 `macos/versions.json` 和 `macos/integration` 指向集成版本，主仓 `manifests/native-rec.json` 固定内核和运行包。内核提交变动时单独看已提交的 `source/` 树，本地未提交修改另计。开发提交领先配套是正常情况。独立重建、实际加载和验收证据查[复现索引](REPRODUCIBLE-RESULTS.md)和[分包验收报告](DEVICE-20261230.md)。公开报告不能证明对应源码已公开。

## 当前启动链

[原正式配套](KERNEL.md)固定内核、恢复镜像和主仓版本。当前开发版的配对见下方[开发基线](#26b123-开发基线)。OrangeFox 启动环境加载[原生运行包](../tools/gpu-native/launch/README.md)，当前 A 槽从橙狐内置选择页启动，运行包负责出帧检查和正常停机。图形使用 YudiGpu 与 TurnipMetal，开发机使用[面板直显](../tools/boot-menu/panel/README.md)，显示控制器直接读取访客表面。实机回退使用直显 v2。共享单拷贝包仍需 Anland 显示桥，保留在电脑端作为直显装配底包。旧 Android 守护进程、旧跑分与主仓重复菜单已退役。恢复镜像原菜单的校验与构建输入仍须保留。

## 26B123 开发基线

**2026-12-31 首次装盘。** [66 层新盘](BUILD-IMAGE.md)展开 Preboot，在单用户模式安装驱动并准备访客服务后，在同一工作盘上用新包 `kit-322a582ac8963370` 冷启动到 Finder。WindowServer 已加载 TurnipMetal 和编译插件，解锁后能用触摸打开 Finder 菜单并用 Esc 关闭。[实机记录](../tools/gpu-native/launch/README.md#独立盘冷启动)同时保留恢复盘副本的对照结果。包号对应本次工作盘和打包器，换盘或改打包器后按新回执识别。

- **八核与驱动基线。** 2027-01-01，16 GiB 设备从橙狐选择 macOS 后进入桌面。`recovery_a 55739d3c`、`boot_a 95e949c6` 和 [直显 v3 八核分组版](../tools/boot-menu/panel/README.md) `kit-aaa9218a04a43e63` 配套，使用 XNU `f2521d49`、KC `8942416e` 和 `xnu.ko 8e30c5ec`。XNU 已识别 E 0–3、P 4–7，独占模式和 ADB 正常。[TurnipMetal 编译缓存](../tools/gpu-native/launch/README.md#更新现有直显桌面的编译缓存) `c040d282` 已通过整轮渲染验收。显示器扩展重开命中 3 项，未再编译，页面仍耗时 2.03 秒。驱动回退须在单用户环境先恢复 `c88a666a`，再切 `kit-880251d57b0e5121`。本轮[连续解码](../tools/bench/vidc/README.md)仅在本地客户端验证，不随桌面自动加载。早先的 `kit-1579ce06ba0c66a7` 已验证[两段共 13,696 MiB](../tools/boot-menu/memory/exclusive/README.md#固定-linux-的份额)和[电量、实体亮度键及睡眠唤醒](REC-BATTERY.md)。睡眠时延与触屏唤醒的后续记录见[电源复测](REC-BATTERY.md#睡眠复测)。
- **最近实测。** 同一工作盘使用 `kit-5ef7dfb1d6477075`。系统睡眠后可用电源键唤醒并正常关机，触屏单点唤醒失败。静置停帧的[帧校验修复](../tools/boot-menu/panel/README.md#壁纸动画停帧)仅经过离线验证，未装机。各项结果见[补测记录](DEVICE-TEST-PLAN.md#补测结果)。
- **当前无线。** `5ef7dfb1` 已通过 [WPA2 个人版实机复测](REC-WIFI-NATIVE.md#wpa2-个人版实机修复)。原生 `en2` 取得地址和默认路由，绑定接口的 HTTPS 请求成功。首次 DNS 解析超时，重试成功。[直接切网和睡眠后回连](REC-WIFI-NATIVE.md#切网与唤醒复测)仍有故障，WPA3 待实测。
- **首次装盘与早期打包。** [默认打包入口](../tools/gpu-native/launch/README.md#离线复现)按[19 项组件](../manifests/native-components.json)和 55 项共享文件核对。键盘盖控制程序和脚本均由宿主构建提供。开发版 XNU `86427bc2` 和原 KC `f563d9f2` 已全量编入 0032 至 0034。七驱动、NFS 布局和原厂代码度量检查通过。虚拟机通过[内存压缩读回](UPSTREAM-PORTS.md#0034-内存压缩)，[橙狐退出及恢复](../tools/gpu-native/launch/README.md#启动后退出橙狐)通过进程隔离测试。KC `f563d9f2` 已在平板完成[桌面压缩与解压实测](UPSTREAM-PORTS.md#0034-内存压缩)。保留该 XNU，先更新 XnuInput 得到 KC `e735ebac`，再更新 XnuDisplay 得到 KC `a7765cd0`，与显示程序 `805cb6d1` 一同装入原生指针包。
- **此前实机记录。** XNU `6c412497` 和 KC `e4d23c45` 的 19 项原生组件和 55 项共享文件均已通过离线装配检查。同一工作盘上的 `kit-598d400d049dfebb` 已恢复[无线启动](REC-WIFI-NATIVE.md#当前证据)，实机可从 macOS 菜单扫描、连接开放热点并经 `en2` 访问外网。一次请求超时后同一连接恢复访问。该版本在 3 Mbps 下持续报蓝牙组帧错误。`kit-b472c9ff863c6538` 用 KC `e4d23c45` 进入 Finder，关机首轮跳过 Preboot，最终卸载全部 APFS 卷，正常返回橙狐。[蓝牙](REC-BLUETOOTH.md#芯片休眠)两轮扫描通过，焦点笔未连上。[键盘盖](REC-KEYBOARD-COVER.md)输入节点可用，触点仍报错。[退役记录](UPSTREAM-PORTS.md#2026-12-31-访客-kc-签名校验)保留旧信任补丁的出处。信任缓存由原厂输入与两项驱动生成，共 18,482 条。
- **上一版直显与回退配对。** 2027-01-01，同一 A 槽和工作盘运行直显 v3 `kit-c7324aa32b3ab677`。KC `55a5702a`、宿主模块 `32786c7c`、GPU 模块 `c6b61ca8`、GPU 服务 `2fa322e5`、显示程序 `2d15b858` 配套使用。[组合验收 fp0101b](../tools/boot-menu/panel/README.md#组合验收-fp0101b) 已完成，重试减少，未观察到帧率提升。这次组合验收对应 13,184 MiB 配套。
- **此前的单段内存与直显装配底包。** 2027-01-01，16 GiB 实机 A 槽使用[选择页与精简宿主](../tools/boot-menu/memory/exclusive/README.md#精简宿主更大的池)，`recovery_a 55739d3c`、`boot_a ca17d858`、`kit-a04be911459f16a0`。橙狐匹配后预留 13,184 MiB，XNU 一次领取整段，比上一版增加 576 MiB。加载保护线 896 MiB。橙狐[自动退出](../tools/gpu-native/launch/README.md#启动后退出橙狐)后 ADB 重连，实测到 26B123 锁屏，Finder、Dock 与 WindowServer 均在运行。本轮保留 48 MiB 转储区，Wi-Fi 驱动与固件就绪。下项交互和联网结果沿用此前验收。
- **历史内存配套。** `boot_a 6d102e83` 与 `kit-251d6ab3363b6f83` 是早期 12,608 MiB 方案，已退出当前回退流程。2026-12-31 验证 XNU 领取 12,608 MiB，解锁后见桌面。首轮精简版 `007ddb78` 因转储表和无线初始化失败停用。
- **此前的输入与无线验收。** [Wi-Fi](REC-WIFI-NATIVE.md) 在橙狐退出后从 macOS 连接开放热点，`en2` 的 HTTPS 请求成功。[焦点笔](REC-STYLUS.md) 已自动回连并在 Safari 画圈。[键盘盖](REC-KEYBOARD-COVER.md) 启动收到 `0x23`，实测 Esc 和触控板移动。实机确认[原生指针](REC-TRACKPAD.md)在滑动和停下后都可见，[组合验收](REC-TRACKPAD.md#组合验收)已完成。[蓝牙面板](REC-BLUETOOTH.md#焦点笔回连)的状态仍未同步。
- **启动。** 新盘按[单用户初装](../tools/gpu-native/launch/README.md#从-66-层盘首次启动)使用 `--install-mode`。已有正常安装回执的工作盘使用与宿主内核匹配的桌面包。当前镜像在橙狐解锁后显示“选择系统”，点 macOS 即可，无需启动前手动挂载或创建 `solo` 文件。
- **接续。** 同版本同条件沿用现有结果。只检查本次变更影响的部分，渲染改动沿用专项验收。[原正式配套](../manifests/native-rec.json)及[对应摘要](../manifests/native-paired.json)仅供配套核对。接手和同步预览不触发重制盘、重装或切包。

**历史回放。** 旧组合菜单与切换生成器已经退出。音频、首次取件、[FIT1 启动回执](REC-FIT-START.md#离线回放)及历史双热点配对仍可独立核对。原镜像重建见[橙狐配方](../tools/reproduce/fox/README.md)。`status` 只列仍待复核的调用，登记问题不会豁免删除检查。

交接时替换对应条目，只留下当前版本、证据位置和下一步。已完成事项从待办移除，旧版命令和实验结论按[历史索引](REPRODUCIBLE-RESULTS.md#查旧版本)查阅。

## 日常操作

在主仓执行，使用 Python 3.11 或更新版本。仅查询时不需要先清理或暂存文件。

| 目的 | 命令 | 如何使用结果 |
|---|---|---|
| 接手 | `python3 -IB tools/verify.py status` | 看组件、保留条件与离线用例复用状态。 |
| 查影响 | `python3 -IB tools/verify.py plan --json` | 默认比较 HEAD 和工作区，包括源码目录内新增文件。未分类项须按实际调用复核。 |
| 工作区同步预览 | `python3 -IB tools/verify.py sync` | 检查工作区候选清单、禁入路径、退役入口和对删除文件的直接引用。未跟踪候选仍未进入提交。 |
| 本地小用例 | `python3 -IB tools/verify.py affected` | 只运行受影响的已登记离线用例，可加 `--check management` 限定管理工具。仍须补受影响功能的验证。 |
| 核对已提交版本 | `python3 -IB tools/verify.py sync --base '@{upstream}' --rev HEAD` | 从本地 Git 读取该范围和目标树，开发中的改动不混入。上游引用必须与计划同步的起点一致。 |
| 正式交付前 | `python3 -IB tools/verify.py release` | 只做本地源码与三仓配套预检，可用 `--fox`、`--kernel` 指定仓库。之后按[交付说明](SOURCE-RELEASE.md)核对干净导出、实物和实机证据。 |

`plan` 和 `sync` 可指定 `--base` 查看跨提交差异。加 `--rev` 时目标提交须已包含组件清单。CI 用当前检出与第一父提交核对删除项，首次提交检查现有入口。一次同步多个提交时，本地应使用实际同步起点覆盖整个范围。所有命令均可加 `--json`。检查失败会返回非零。同步检查不扫描全部历史中的敏感内容，也不会提交或上传。公开之前仍须检查拟推出的各提交及私有资料边界。只同步开发源码时无需让橙狐跟随每次文档提交。记录正式配套时按内核、主仓、橙狐的顺序固定各自版本。

## 如何让旧实现退出

- 改入口时一起改组件清单。主仓使用 `components`，配套仓使用 `repositories.kernel` 或 `repositories.fox` 下的 `components`。同仓依赖写入 `needs`，跨仓影响用 `affects` 指向主仓组件。未启用的实验不设置运行依赖。用 `required` 登记必须存在的具体文件，`watch` 匹配其他输入，`needs` 指向直接依赖。一个文件可以影响多个组件。路径相对所属仓，通配符 `*` 也匹配子目录。不要按扩展名一律忽略文档，部分说明会打包进工具。
- 正在使用的组件标为 `active`。配套依赖标为 `dependency`，独立试验标为 `experiment`。两者均注明何时复核。新旧共存时旧项标为 `retiring`，写明 `replacement` 和 `until`。使用方仍依赖它时，保留这条边。
- 替代路径通过适用验收后核对构建、打包、部署、运行、故障采集及恢复入口。再解除依赖，移除已确认无用的文件，转为 `retired`，以 `absent` 记录不应回来的路径。只保留简短替代关系，历史实现由 Git 追溯。工具不自动删除。静态引用检查只覆盖部分脚本字面量，动态路径、私有配套和外仓引用需要单独确认。
- 本地检查记录只写入主仓忽略的 `out/verify/`。已提交的删除引用按仓库、起止提交和检查脚本复用最近一次扫描，原命中仍然阻塞同步。`removed_review` 是 `review` 中已删除的部分。工作区预览不复用该扫描。只对登记的输入、验证脚本和运行环境一致的离线检查复用。记录缺失、失败或输入变化时重新判定。构建、设备或发布验收不从该目录推断。
