# 复现实机基线验收

目标硬件为 yudi Android ARM64 平板，宿主使用相容的 Android FKI、原厂 KGSL、16 KiB 共享页组分配器和 Anland 显示桥。准备可独立启动的 macOS 测试访客、现役配套的测试工具，以及能够正常登录该访客的测试账号。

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
  iss-earth-main10.mp4
ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,profile,width,height,pix_fmt,avg_frame_rate,duration \
  -of default=nw=1 iss-earth-main10.mp4
```

如需看编解码条件是否一致，用 `ffprobe` 核对格式。视频文件摘要只在使用相同编解码器版本和设置时用于逐字节比较。

## 运行一轮组合负载

设定本次会话的 `DIAG_DIR`、`RUN_ID` 与 `SESSION_ID`，在 Android 测试设备上运行采集。预检需实际收到访客时钟锚点、统一日志流、KGSL 提交和退休、IRQ、池样本、面板和至少一个共享源。对照面板与原始共享源时，只有同一 serial 的样本才能作为逐帧证据。

```sh
: "${DIAG_DIR:?}" "${RUN_ID:?}" "${SESSION_ID:?}"
sh "$DIAG_DIR/arm-gpu-diagnostics.sh" "$RUN_ID" "$SESSION_ID" 600
sh "$DIAG_DIR/capture-gpu-first-fault.sh" pixels "$RUN_ID" preflight
```

1. 先取空闲池样本。启动同一 Safari WebGL 压力页，设时长 150 秒、负载 150、种子 20261202。用页面回执确认真实帧更新，并进入 WebGL 计数持续增长阶段。
2. 启动第一段视频。保留可见叠加截图、递增视频 PTS，以及同时间窗增长的 Safari WebGL 计数。以两项实际计数的时间窗相交确认并发。
3. 使用系统的锁屏功能。刚进入锁屏时，记录数秒可见的壁纸连续运动，并关联实际共享帧。静置约 30 秒后的停止更新单独标为 `idle`；Android 面板可能继续显示最后一帧。触摸唤醒后标为 `active`，必须再次看到壁纸内容连续运动，然后正常解锁。壁纸运动用连续截图或短录像确认；时钟、光标和呈现计数的变化不足以单独证明壁纸在动。进入锁屏即静止或触摸唤醒后仍不恢复时锁存首故障。解锁后继续观察 Safari 的有效帧，播放第二段视频验证恢复后的解码和呈现。
4. 记录两个播放器自然退出的时间，在退出后至少 30 秒读取视频池和宿主 GPU 导入占用。将各项与各自基线比较，并记录预算拒绝、16 KiB 页组拒绝、回收及重试的区间增量。
5. 首次异常立即锁存并留存时间、阶段、前后序号、面板、共享源以及 IOSurface ID 和 seed。待采集落盘后结束负载。健康结束时用 `stop` 收尾。

```sh
sh "$DIAG_DIR/capture-gpu-first-fault.sh" phase "$RUN_ID" lock-idle idle
sh "$DIAG_DIR/capture-gpu-first-fault.sh" phase "$RUN_ID" wake active
# 观察到异常后执行以下命令。
sh "$DIAG_DIR/capture-gpu-first-fault.sh" guest-fault "$RUN_ID" "$OBSERVED_SYMPTOM"
# 健康结束时执行以下命令。
sh "$DIAG_DIR/capture-gpu-first-fault.sh" stop "$RUN_ID"
```

## Magisk 启动

只在受信任的 yudi Android 设备上使用本项目的 Magisk Action 包。Action 使用本机配置选择启动器、Anland Activity 及显示 socket、私有镜像和会话标识。配置通过本机外置文件提供，按本机的安装位置校验 Launcher 与组件摘要。

现役启动器接口为 Android root shell 中的 `sh "$YUDI_LAUNCHER" "$SESSION_ID" desktop`。默认配置可以启用访客网络，关闭网络用 `YUDI_RECOVERED_NETWORK=0`。Anland 的 SurfaceView 就绪后才载入访客。启动器内依次等待 XNU hostcall、宿主服务和显示桥。宿主与桥 wrapper 自行进入各自的 Debian ARM64 namespace。成功回执包括启动时刻、宿主和显示桥进程标识。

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
