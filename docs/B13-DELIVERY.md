# B13 安装与验收

**适用范围**为 yudi、兼容的 Android FKI、macOS 27.2（26B123）和 Anland。B13 使用带采样的直接渲染组合。默认安装包仍使用 `legacy`。

**版本边界。** [688268e 的安装包](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/50527972505)在已有 FKI 与 Anland 的平板上验证了备份副本安装、原地升级以及停机后的离线回退。运行中回退曾在访客关机时发生内核崩溃。没有正常关机回执时，保留原盘和状态目录，不要强行切换。以下只供显示使用的 DMA16 新模块尚未进行整机验收。

在 ARM64 macOS 构建机排队超时时，可以从 `Build yudi installation kit` 选择 `graphics=b13`，勾选 `b13_intel`。这个选项只切换访客编译机，默认关闭。交付的插件仍为 `arm64e`，播放器仍为 `arm64`。Intel 构建机用同一份播放器源码另编一个本机临时程序检查 x420，临时程序不会打进安装包。ARM 播放器的实际播放仍需在平板验收。

在 `codex/gpu-b13-source` 开发分支上，修改 `install-kit.yml` 监听的文件且推送的最后一条提交消息以 `[b13-intel-kit] ` 开头时，Actions 会按 B13、`fki-loans-v1` 和 Intel Mac 组合从当前提交构建。该组合只生成实验安装包，保持主分支固定输入与发布渠道不变。

### 访客关机检查

`0031-linux64-decline-shutdown-stackshots.patch` 只在 hosted XNU 已进入关机时拒绝新的用户态栈快照。此时可能少一份卡顿报告。内核发起的诊断、已有报告读取、启动记录和 APFS 卸载保持原流程。只换宿主程序不会改变正在运行的访客内核。

在主仓执行 `python3 tools/check-hosted-shutdown.py "$DVM_ROOT/out/k27/xnu"` 检查已打补丁的源码。实机使用独立工作盘，在新 KC 启动后正常关机，按同次启动的日志顺序检查以下三项。

1. `YUDI_SHUTDOWN_STACKSHOT` 同时包含 `willshutdown=1` 与 `result=ENOTSUP`。若这次没有快照请求，只能确认正常退出。
2. `numMountedAPFSVolumes 0` 与 `vfs_unmountall(system) end`。
3. `guest halted, run ended`、当前加载器退出及安装器回执 `YUDI_GUEST_HALTED`。出现 panic 或丢失关机回执时停止切换。

### 新版 B13 的设备要求

- 安卓需要可读的 `/dev/dma_heap/system`。普通数据和命令环从这里分配。安装器在准备安装、升级和发起切换前检查该设备，缺失时中止。恢复旧版与查看状态仍可使用。
- 显示桥保留 `/dev/yudi-dma16`。同次工作流按 `graphics` 选择外部模块。手工编译需在调用 `tools/build-kmods.sh` 时设置 `YUDI_GRAPHICS=b13`。用 `modinfo -F yudi_profile yudi_dma16.ko` 核对输出为 `b13`。旧套件请保留整组模块和启动器用于恢复。
- [视频尺寸分配检查](../tools/on-device/video-group-check.c)增加 `--system` 选项，在平板上同时持有三份 26.39 MiB 缓冲再关闭。不带参数仍是旧 DMA16 的对照用例。该检查不涉及 GPU 导入或实际播放。

## 取得配套版本

1. 在 [Build yudi installation kit](../.github/workflows/install-kit.yml) 选择目标分支，手动运行并选 `graphics = b13`。等待所有子任务通过。下载同一次运行的 `yudi-install-kit`。需要验收时另取同一次运行的 `yudi-source` 和 `yudi-b13-helpers`。解开源码包里的 `yudi-source.tar.gz`。工具包单独解压到空目录。
2. 在 Linux x86_64 或 WSL2 的空目录解包。也可从源码根运行 `python3 -B tools/get-yudi-kit.py --graphics b13 --branch codex/gpu-b13-source --run "$RUN_ID" --output "$HOME/yudi-b13-kit"`。将分支和运行编号改成实际值。省略 `--run` 时只找所选套件的成功运行。
3. 进入含 `yudi.py` 的目录核对整包。下列命令不会连接平板。

~~~bash
sha256sum -c SHA256SUMS
python3 -B prepare.py --check
~~~

检查输出应包含 `Graphics and app kit verified`、提交号和 `b13`。宿主、访客、内核模块和安装器按同一提交配对。ARM64 宿主使用 `xm2v-hostcall`、`libxnu_m2v.so`、Vulkan 加载器和 Turnip。访客只带 arm64e 的 XnuCpuMetal 主程序。混入旧宿主、VirGL 或旧插件动态库会中止装配。另一个 Android 内核仓库负责 boot 镜像。

## 选择安装方式

| 设备状态 | 操作 |
| --- | --- |
| 首装到独立工作盘 | 按[安装指南](INSTALL.md)备份并检查空间，按[自动安装入口](DEVICE-KIT.md#自动安装入口)执行 `plan` 和 `install`，使用已有的本地系统盘输入。保留包外的状态目录。 |
| 已有安装器管理的运行会话 | 按[原地升级](UPGRADE.md)在新目录执行 `upgrade`。安装器核对正在运行的盘和版本，只传不同的文件。保存工作后执行 `apply --shutdown-guest`，访客负载变化时同步替换整个插件。 |
| 试运行完成 | 核对 `YUDI_SHARED_FRAME`、可交互的 Finder 和对应会话。升级需再执行 `confirm --confirmed-desktop`。新安装的启动按钮见[模块配置](MAGISK.md)。 |
| 试运行失败 | 按[回退步骤](UPGRADE.md#4-出现问题时回退)在同一升级状态目录恢复旧套件。关机或写盘状态不明时保留现场，先查回执。 |

默认按钮、发布标签和测试盘互相独立。发布工作流为 B13 保留 `runtime-vX.Y.Z-b13.N` 预发布标签。它只取同一提交的 B13 成功构建，检查图形套件标识与各组件摘要。升级不更换 macOS，不提供系统盘或个人密钥。

## 生成组合验收工具

在对应的源码根运行。需要 Bash、Python 3.12、ADB 和设备侧 root。使用安装器启动且仍在运行的桌面，Anland 设为 1280 × 800。私有目录应放在源码之外。**仅生成工具不触发测试。**

- `STATE` 指向此次安装或升级的状态目录，包含 `session.json` 和 `prepared/`。保留升级生成的 `full.tar.gz`。工具由启动器摘要、工作盘和会话记录生成，无需手写历史路径或 PID。
- `HELPERS` 指向解压后含 `helpers.json` 的目录。生成器核对安装器、宿主、访客和这两个工具的版本以及文件摘要。`arm` 将 Android 读端送进本轮采集目录。`setup` 把播放器写入访客本轮测试目录并执行签名校验。无需预装这两个工具。旧设备仍可用 `--reader` 替代 `--helpers`，此时需自备旧读端和预装在素材目录里的播放器。
- `FIXTURE` 是访客 `/private/var/tmp/` 下已有的目录名，需含图形用户可读的 `nasa-iss-earth-main10.mp4`。按[素材说明](VALIDATION.md#准备公开实拍素材)准备 22 秒 4K Main10 片段。系统镜像、SDK 和视频素材均不随源码发布。
- `LOGIN`、`GUI_UID` 对应已登录的 macOS 图形用户。`TAG` 为此次唯一短名。下例假定这些变量已设置。页面、回环服务、CPU 采样及视频控制由主仓提供。无需提供密码。

~~~bash
set -e
ctl="$HOME/yudi-private/$TAG"
python3 -B tools/gpu-b13/prepare_combo.py --state "$STATE" --tag "$TAG" \
  --helpers "$HELPERS" --fixture "$FIXTURE" --login "$LOGIN" --uid "$GUI_UID" --output "$ctl"
~~~

[源模板](../tools/gpu-b13/combo)共 23 个，包含电脑侧的 9 个调度脚本和 Android 侧的 14 个阶段脚本。生成器从[主仓采集目录](../source/yudi-integration/diagnostics)另取 5 个探针，生成会话标识、校验清单和传输包。控件、证据和安装状态均含本地信息，不能提交。

| 采集脚本 | 与实测副本对齐后的处理 |
| --- | --- |
| `arm-gpu-diagnostics.sh` | 沿用主仓的实时打包及摘要核对，避免固定压缩副本与转发器不同步。 |
| `capture-gpu-first-frame.sh` | 沿用可配置读端路径，检查面板和共享源的前后帧。 |
| `capture-gpu-first-fault.sh` | 补齐显示桥翻转失败。增量读取本次会话日志，处理换文件、截短和跨批次半行。 |
| `forward-gpu-guest-log.sh` | 合入 WindowServer 根窗口与采样事件，限制进程、字段和频率，保留原有命令探针。 |
| `collect-gpu-guest-incident.sh` | 保留现场采集和控制台校验。只有匹配当前组合会话的严重故障才请求停载。 |

## 实机操作与计分

仅在计划执行组合验收时运行。每个阶段成功后再进入下一阶段。在真实设备上执行会打开应用、调整窗口、播放视频和锁屏。

~~~bash
bash "$ctl/full.sh" arm
bash "$ctl/full.sh" setup
bash "$ctl/full.sh" load
~~~

`arm` 绑定已加载的宿主、桥和模块，检查首故障、跟踪及像素采集。`setup` 核对 WindowServer 使用的插件及窗口位置。`load` 执行 Safari 150 × 240 秒、多窗口、首段 4K、动态锁屏、静置和唤醒。看到密码框后执行 `unlock-start`。准备解锁时执行 `unlock-submit`。脚本会轻按 Shift 再唤醒一次，最多等约 6 秒。等到 `UNLOCK_FRAME_READY` 且密码框可见后，操作者立即在设备上解锁。静置时的重复上屏不算新帧。没有新帧时保留 `unlock-wake.log`，检查唤醒阶段，不记作密码提交失败。回到原 Safari 窗口再执行 `unlock-done`。三个动作都使用 `bash "$ctl/full.sh" 动作名`。

~~~bash
bash "$ctl/full.sh" after
bash "$ctl/full.sh" collect
SESSION=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["tag"])' "$STATE/session.json")
python3 -B tools/gpu-b13/score.py "$ctl/abc/evidence" --run "combo-ring-$TAG" \
  --session "$SESSION" --output "$ctl/report"
~~~

`after` 运行解锁后的 90 秒 Safari 和第二段 4K。严重故障或证据失效时停止推进，保留首故障。故障采集完成且存在 `finished` 后可执行 `archive` 与 `collect`，避免再次施压。普通超时单独记录，锁屏静置按 idle 处理。

[综合评分](../tools/gpu-b13/score.py)按页面、WebGL、实际交付帧、帧间隔、x420、CPU、内存和回收、KGSL 提交与退役、窗口事件分项报告。可加 `--baseline 旧目录/score.json`。输出目录必须全新。`report.md` 用于阅读，`score.json`、`metrics.json` 和 `frame-gaps.json` 用于对照。退出码 2 表示报告含需核对项。缺少结束边界时保留覆盖告警。画面正确、交互和解锁仍需结合截图与操作记录判定。


## 单独构建验收工具

[源码与打包脚本](../tools/gpu-b13/helpers/)属于验收工具，不参与日常的 Metal 渲染。默认由 B13 安装包工作流构建。Android 端用 Linux x86_64 和 NDK 27.0.12077973，访客端用 Apple Silicon macOS 和 Xcode。两边在相同提交的源码根运行，`REV` 为完整提交号。下面的构建目录必须尚不存在。

~~~bash
# Linux
export ANDROID_NDK_HOME="$ANDROID_SDK_ROOT/ndk/27.0.12077973"
bash tools/gpu-b13/helpers/build.sh android "$HOME/b13-reader" "$REV"
# Apple Silicon macOS
bash tools/gpu-b13/helpers/build.sh macos "$HOME/b13-player" "$REV"
~~~

将两份输出保留目录结构放在同一电脑，再执行下列命令。生成的 `$HOME/b13-helpers` 可直接用于 `--helpers`。

~~~bash
python3 -B tools/gpu-b13/helpers/package.py "$HOME/b13-reader" "$HOME/b13-player" "$REV" "$HOME/b13-helpers"
~~~

- [Android 读端](../tools/gpu-b13/helpers/read-display-dmabuf.c)限定 `display-bridge`、当前尺寸和 `yudi-dma16`。只读映射，等待写入方，按 [Linux DMA-BUF 同步接口](https://docs.kernel.org/driver-api/dma-buf.html)成对发出 CPU 读取开始和结束通知。平台须允许当前采集进程调用 pidfd 和 DMA-BUF 接口。读到的 BGRA 样本仍需结合前后帧序号判断，只在采证时复制。
- [播放器](../tools/gpu-b13/helpers/playback.m)为普通 macOS arm64 应用，显示 AVPlayerLayer 并使用 [AVPlayerItemVideoOutput](https://developer.apple.com/documentation/avfoundation/avplayeritemvideooutput) 观察实际输出。只计递增的显示时间戳。验收要求片长为 22 秒，播放器进度和末次取到的画面均须进入最后一秒。时长、可见性、两平面 x420 及 IOSurface 信息随日志交给综合评分。观察帧数不会替代屏幕交付率，也不证明硬件解码。
- 原始实现未找回。两项替代实现沿用既有调用方式与日志字段。历史分数只说明原版本表现。首次实装需观察读端有效样本、访客程序加载、可见播放及两段视频回执。签名、输出或权限检查未过时保留日志并停载。
