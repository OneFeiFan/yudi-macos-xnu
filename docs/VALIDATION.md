# 复现实机基线验收

按成果选择[已验证的源码版本和复现步骤](REPRODUCIBLE-RESULTS.md)。B13 请先读[组合验收操作与独立依赖](B13-DELIVERY.md)。默认套件的实机记录按各自版本保留。

目标硬件为 yudi Android ARM64 平板，宿主使用相容的 Android FKI、原厂 KGSL、16 KiB 共享页组分配器和 Anland 显示桥。准备可独立启动的 macOS 测试访客、现役配套的测试工具，以及能够正常登录该访客的测试账号。

## 2026 年 12 月 19 日 A5 开发构建

[共享环与显示更新](../source/xnulinux/gpu/xnu-m2v-remote/README.md)记录在 yudi 测试盘上完成的实机组合。[实测清单](../manifests/host-m2v-a5-20261219.json)包含配对产物的摘要、环境、告警与未解决的问题。默认安装套件仍走原有路线。A5 的渲染源码已归并到 `9b89bdc`，此处的可移植采集脚本只做了离线验证。

- [Safari 压力页](../tools/guest-tests/safari/README.md)提供两段负载的静态页面。实测负载为 150，种子为 20261202，时长分别为 240 秒、90 秒。页面帧、WebGL 帧与显示桥实际新帧分别统计。
- 采集前由本次启动记录确定工作盘、会话标签、控制台及显示桥 PID。把下列变量与后文 `DIAG_DIR` 等变量放在同一个 Android shell 中设置。脚本不能替你启动或停止 Safari、窗口和视频负载。
- `YUDI_GPU_DIAG_SESSION_DIR` 指向本次 `visible-ab` 目录。未设置时仍使用 `/data/local/tmp/xnu-native-e2e-test/visible-ab`。默认每核追踪区为 4096 KiB，A5 使用 12288 KiB。测试结束查看各核记录是否覆盖。

~~~sh
export YUDI_GPU_DIAG_SESSION_DIR="$RUNTIME_DIR/visible-ab"
export YUDI_GPU_DIAG_CONSOLE="$RUNTIME_DIR/console"
export YUDI_GPU_DIAG_TRACE_KB=12288
export YUDI_GPU_DIAG_READER="$READER_PATH"
~~~

`RUNTIME_DIR` 是当前会话挂载的运行目录，`READER_PATH` 是配套的只读显示采样工具。[B13 验收工具](B13-DELIVERY.md#单独构建验收工具)提供读端与视频播放器的替代源码、构建入口和版本核对。缺少读端时，像素自检会记录 `reader_unavailable`，此时不能声称验证了共享源像素。采集器按运行时脚本生成压缩日志程序并核对摘要，无需把某一轮的内容和路径写进源码。

确认 `probes.log` 包含上屏监测记录，并查看 `pixel-preflight/status.log` 中的面板和源槽完成标记。缺少会话 kernel.log 的旧版仅提供部分覆盖。监视器要求日志追加写入。换文件、消失、长度回退和短读按采集失效处理。同一个文件在两次轮询间截短并重新增长到原长度以上仍可能漏检。持续无进展只在 active 阶段按满八秒判定。新的上屏拒绝、重取放弃和宿主错误触发首故障。单纯重取成功或锁屏静置不触发。


## 2026 年 12 月 13 日实机结果

[共享显示与完成回调](DEVICE-20261213-COMPLETION.md)记录当时源码的组合负载、权限修正和安装包范围。复现时将 Anland 自定义分辨率设为 1280 × 800。测试只在原工作盘完成。

## 2026 年 12 月 12 日实机结果

同一套访客 KC 先通过了 [16 KiB 映射和释放](../manifests/hosted-validation-20261212.json)，随后更换宿主渲染器，完成 [第 33 个上下文、组合负载和启动顺序验收](../manifests/hosted-va48-20261212.json)。两次启动的范围不同。

| 阶段 | 观察结果 |
| --- | --- |
| 上下文分配 | 原宿主同时有 32 个上下文时，第 33 个初始化失败了四次。新宿主在这台 Adreno 725 上获得 48 个虚拟地址分区。独立用例成功打开 33 个上下文，关闭、重开末项，再全部释放。分区预留的是 GPU 虚拟地址，不能据此推算物理内存占用。 |
| 组合负载 | 首次启动时宿主尚未就绪，出现两次连接失败和一次 WindowServer 退出。系统自行恢复后，Safari、窗口操作、两次 4K 播放和锁屏解锁均完成，负载期间未见第二次退出。2,443 条连续显示记录全部为 `shared,1,0`，其中 2,023 条落在组合测试窗口内。 |
| 仅调整启动顺序后 | 保持宿主二进制和访客不变，单独验证一次冷启动。宿主就绪后再加载 XNU，成功进入桌面。采集到的前 281 帧仍为共享单拷贝，未再观察到上述连接失败或 WindowServer 退出。 |

Safari 压力页两轮平均帧间隔约 381 和 353 毫秒。锁屏和解锁过渡出现三次 Core Animation 等待超时。第二段视频出现一次页组拒绝，未见配额拒绝，无法确认该次请求是否重试成功。两次视频退出后视频池各自回到播放前的水平，解锁后基线比锁屏前高约 53 MiB。预检抓到了面板和三个源缓冲，但静止时无法从 CSV 确认同帧对应，逐帧像素一致性仍未验证。

## GitHub 构建入口

在 GitHub 项目草稿的仓库根运行，`components` 以当前已接入的组件为范围。构建结果的清单应记录预期组件及其实际状态。

```sh
python3 tools/build.py verify
python3 tools/build.py components --output out
```

`.github/workflows/ci.yml` 使用同一入口验证源码清单和构建通用组件。Android Anland、显示桥与宿主 GPU、macOS 访客、系统外集成分别维护依赖，当前接入情况见 [源码清单](SOURCE-MANIFEST.md)。

在电脑上运行 [基础盘构建脚本](BUILD-IMAGE.md)，按固定摘要从公开 OCI 来源获取镜像层。装配使用新的输出目录，完成后记录磁盘 SHA-256，保留基础盘供后续恢复。

```sh
mkdir -p "$HOME/yudi-build"
python3 tools/build.py image --download \
  --inputs "$HOME/yudi-build/cache" \
  --output "$HOME/yudi-build/base-26B123"
```

装配流程复用已有 `02-assemble.sh`、`03-asif2raw.sh` 与 `04-verify.sh` 支持的输入格式及检查。每个 overlay 的覆盖范围以当前装配记录为准。

## 先核对构建

1. 按 [源码清单](SOURCE-MANIFEST.md) 固定 Turnip、BGRA wrapper/runtime 和宿主 renderer/daemon 的基座与叠加顺序。记录源码摘要、产物摘要、工具链和 SDK 版本，执行文件以本地编译结果为准。
2. 从固定的 Mesa 源文件顺序生成描述符补丁和常量补丁。复现描述符对照 dylib 的摘要后再构建最终版本。运行 `verify-graphics-state.py` 检查 84 字节常量状态、原描述符形状、地址重定位、分配失败和换 BO。运行 `verify-binary.py` 检查 ABI 与签名。
3. 运行 `verify-retained-copy.py`，检查首读的原始字节、分配前的映射约束和访问结束后才注册。运行宿主 AArch64 配对的 `map-on-board` 夹具，核对原 FD、页组地址、邻接合并、前缀读取、旧输运回退和资源释放。
4. 保留可用的访客 bundle，在测试盘启用配对组件，再冷启动访客。用本地哈希和加载进程记录核对实际版本，确认 WindowServer 输出 `YUDI_DARWIN_DESCRIPTOR_STATE_PRIVATE`、`YUDI_DARWIN_GRAPHICS_CONSTANT_STATE_PRIVATE` 和 `YUDI_IOSURFACE_SEEDED_BGRA`。诊断采集可用前用启动器保留冷启动 trace 与内存池样本。

源代码独立重建需要清单列出的完整输入快照。当前结果记录的是已固定构建的重放和实机验收。以干净 checkout 出发的端到端构建和升级还需要补齐清单所列的工作流接入。

## 准备公开实拍素材

从 NASA 下载 `ISS_Crew_Earth_Observations_2160p.mp4`。从 00:12 取 22 秒，保留 3840×2160，转成 24 fps、HEVC Main 10。播放验证使用相同片段并记录解码输出尺寸、x420 平面、递增 PTS 和进程自然退出。 [NASA 下载页](https://svs.gsfc.nasa.gov/30771/)

```sh
ffmpeg -ss 12 -i ISS_Crew_Earth_Observations_2160p.mp4 -t 22 -an \
  -vf 'fps=24,format=yuv420p10le' -c:v libx265 -preset ultrafast -crf 24 \
  -x265-params 'pools=12:log-level=error' -tag:v hvc1 -movflags +faststart \
  nasa-iss-earth-main10.mp4
ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,profile,width,height,pix_fmt,avg_frame_rate,duration \
  -of default=nw=1 nasa-iss-earth-main10.mp4
```

如需看编解码条件是否一致，用 `ffprobe` 核对格式。视频文件摘要只在使用相同编解码器版本和设置时用于逐字节比较。

## 启动与上下文检查

在没有运行访客的环境中，先按 [第 33 个 GPU 上下文](../tools/guest-tests/README.md#第-33-个-gpu-上下文) 使用独立 socket 验证宿主。结束后释放测试守护进程。分区数以实际的 `KGSL_DIAG va-slices=` 记录为准，预留更大范围失败时会选择较小的范围。

使用 [启动脚本](../tools/device-launch/start.sh) 和独立 runtime 时，若 FKI 已发布 `/sys/class/misc/xnu-hostcall/dev`，检查会话的 `.launcher.status`。应按顺序看到 `host_start order=before_insmod`、`host_ready`、`stage=insmod event=stage_start` 和 `launcher_ready`。旧 chroot 或由模块注册通道的设备仍先加载模块。启动器就绪后还要检查显示桥的呈现计数以及实际桌面。遇到启动失败时保留本次宿主日志和内核记录。

## 运行一轮组合负载

[前一轮对照结果](DEVICE-20261213-IB.md)记录了锁屏合成超时。锁屏准备、Core Animation 观察者与围栏、SkyLight 事务与解码超时只记为 `note`，继续组合负载。用 `guest-events.log` 对照 `samples.log`、帧序号和交互回执，按阶段、进程统计告警和恢复情况。单次超时不占用首故障位置，不能单凭超时判失败。

遇到持续无响应、异常黑屏或花屏、实际分配失败、渲染进程退出、GPU 挂起、恢复失败、画面数据损坏或共享单拷贝失效，立即锁存首个严重故障并停载。负载控制脚本应在发现 `guest-fault`、`incident` 或 `finished` 后停止发出操作。Safari 报告 `finish completed` 后立即将已静止的阶段设为 `idle`，避免把结束页当成停帧。

设定本次会话的 `DIAG_DIR`、`RUN_ID` 与 `SESSION_ID`，在 Android 测试设备上运行采集。预检需实际收到访客时钟锚点、统一日志流、KGSL 提交和退休、IRQ、池样本、面板和至少一个共享源。对照面板与原始共享源时，只有同一 serial 的样本才能作为逐帧证据。

```sh
: "${DIAG_DIR:?}" "${RUN_ID:?}" "${SESSION_ID:?}"
sh "$DIAG_DIR/arm-gpu-diagnostics.sh" "$RUN_ID" "$SESSION_ID" 600
sh "$DIAG_DIR/capture-gpu-first-fault.sh" pixels "$RUN_ID" preflight
```

1. 先取空闲池样本。启动同一 Safari WebGL 压力页，设负载 150、种子 20261202。早期基线为 150 秒。复现上表的组合负载时，锁屏前运行 240 秒，期间反复缩放 Safari 窗口、最大化日历并最小化和恢复窗口。解锁后另开 90 秒一轮。两轮都用页面回执确认真实帧更新，记录页面被其他窗口覆盖的时间与 WebGL 计数。
2. 启动第一段视频。保留可见叠加截图、递增视频 PTS，以及同时间窗增长的 Safari WebGL 计数。以两项实际计数的时间窗相交确认并发。
3. 使用系统的锁屏功能。刚进入锁屏时，记录数秒可见的壁纸连续运动，并关联实际共享帧。静置约 30 秒后的停止更新单独标为 `idle`；Android 面板可能继续显示最后一帧。触摸唤醒后标为 `active`，必须再次看到壁纸内容连续运动，然后正常解锁。壁纸运动用连续截图或短录像确认；时钟、光标和呈现计数的变化不足以单独证明壁纸在动。进入锁屏即静止或触摸唤醒后仍不恢复时锁存首故障。解锁后继续观察 Safari 的有效帧，播放第二段视频验证恢复后的解码和呈现。
4. 记录两个播放器自然退出的时间，在退出后至少 30 秒读取视频池和宿主 GPU 导入占用。将各项与各自基线比较，并记录预算拒绝、16 KiB 页组拒绝、回收及重试的区间增量。
5. 首次严重故障立即锁存并停载，保留时间、阶段、前后序号、面板、共享源以及 IOSurface ID 和 seed。采集落盘后再恢复。正常完成或仅有超时告警时用 `stop` 收尾。

```sh
sh "$DIAG_DIR/capture-gpu-first-fault.sh" phase "$RUN_ID" lock-idle idle
sh "$DIAG_DIR/capture-gpu-first-fault.sh" phase "$RUN_ID" wake active
# 仅在观察到严重故障时执行，普通图形超时由脚本自动记录。
sh "$DIAG_DIR/capture-gpu-first-fault.sh" guest-fault "$RUN_ID" "$OBSERVED_SYMPTOM"
# 负载结束且未触发严重故障时执行。
sh "$DIAG_DIR/capture-gpu-first-fault.sh" stop "$RUN_ID"
```

## Magisk 启动

只在受信任的 yudi Android 设备上使用本项目的 Magisk Action 包。Action 使用本机配置选择启动器、Anland Activity 及显示 socket、私有镜像和会话标识。配置通过本机外置文件提供，按本机的安装位置校验 Launcher 与组件摘要。

当前 Actions 安装包在 Android root shell 中使用 `sh "$YUDI_LAUNCHER"` 或 `sh "$YUDI_LAUNCHER" "$SESSION_ID" observe`。入口先校验版本和工作盘。Anland SurfaceView 就绪后才载入访客。已有 hostcall 时先启动配套宿主，显示桥在访客设备注册后启动。两个进程使用安装包自带的 ARM64 运行库。默认不配置外网，不调用历史测试目录的网络或停止助手。手动选择与恢复见 [Magisk 指南](MAGISK.md)。

Magisk 在模块卡片提供 Action 按钮，点击会运行模块的 `action.sh`。 [Magisk 模块脚本指南](https://topjohnwu.github.io/Magisk/guides.html#shell-scripts-sh)

Action 在已有访客运行时报告当前状态。启动失败时保留日志，确认明确的故障点后再由维护者恢复。点击 Action 的新入口仍需与待发布包一起完成干净环境验收。

## 升级与失败恢复

先从自己的已安装版本导出组件版本摘要和 ABI 清单，用 CI 产物同批次的清单计算升级范围。

```sh
python3 tools/build.py update-plan --installed VERSION_JSON
```

`update-plan` 只计算范围。实际安装由使用者确认后调用对应平台的部署入口，统一安装事务仍待接入。升级同时影响宿主、访客或 Android 消费端时，先确认同批次的宿主调用协议、显示帧格式和 fence ABI 相容，使用配套的一组产物。升级前保存镜像备份、旧宿主组件和完整访客 bundle。使用完成写入的测试镜像，在独立输出中检查新签封与摘要。由安装事务原子切换访客 bundle，记录原子切换结果，启动后核对版本、显示桥和首故障采集。

若装配或摘要检查失败，保留失败产物与回执，继续使用当前运行版本。若切换后的启动失败，先保全首故障证据，再选择同一旧版清单下的完整宿主与访客组合恢复。若测试盘在异常断电后无法读取，使用个人备份恢复到另一份工作盘并保留出错镜像供诊断。

## 判读与公开结果

- 对所有实际提交的显示帧核对 `shared,1,0` 和连续 serial，检查 active 窗是否有异常停帧。对同一 KGSL 上下文按序号配对提交、退休和抢占回执。
- 记录 Safari 的完成状态、有效 WebGL 帧数、隐藏时长、上下文丢失和绘制错误。锁屏静止段单独记录。
- 对视频池分别记录基线、峰值、进程退出和退出后 30 秒数值。宿主导入总量单独记录。通过日志区分共享额度、物理页组拒绝和已实际发生的回收重试。
- 报告任何目视异常无法与共享源同帧配对的情况。对外只提交脱敏后的阶段结果、源码和产物摘要、统计汇总以及明确授权使用的素材出处。

## 公开源码分支的独立构建

- 从 GitHub 匿名克隆了公开预览分支。公开组件构建通过并产出 Arm64 Linux 的 Anland 守护进程和 Magisk ZIP。 [公开组件 CI](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47422605214)
- Android consumer 补丁已在固定的公共 Anland 源码上应用并构建。GitHub 产物是用稳定 NDK r29 构建的 unsigned APK，实机安装需匹配设备的应用签名。 [Anland APK CI](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47422932167)
- 从固定 OCI 来源下载了一层并核对其长度和 SHA-256。另从现有的 66 层缓存，在隔离目录完整生成 50,000,000,000 字节的基础盘，并验证 ASIF 层、主备 GPT、三个分区和 APFS 容器。此项仅验基础盘，完整设备启动盘仍待接齐访客和宿主构建。
