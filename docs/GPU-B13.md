# B13 直接渲染源码

**实验性。** [安装、升级与组合验收](B13-DELIVERY.md)使用同一提交的 B13 采样版。默认套件仍为 `legacy`。实测成绩来自历史工作盘。安装包与新分配路径的验收范围见[版本边界](B13-DELIVERY.md)。

[原生 glmark2 网格与 Metal 对照](../tools/glmark-native/README.md)记录了同一块 GPU 在单张提交和四张合批下的离屏吞吐量，以及提交前后的等待时间。

## 共享内存与处理器分配

B13 的普通缓冲和每个会话的命令环只打开 Android 系统堆。XnuDrm 将离散的 4 KiB 物理页映射为访客所见的 16 KiB 页。窗口交接仍能借用现有缓冲。缺少系统堆时不再转用旧页组分配器。

B13 专用的 `yudi_dma16.ko` 保留上屏分配、借用访客页、引用计数和故障统计。它不注册普通快速分配设备或空闲缓存回收器，普通分配请求被拒绝。显示桥在 1280 × 800 下用三份 32 位缓冲，共 11.72 MiB。1,568 MiB 是额度上限，32 MiB 是额度内的上屏保障，两者都不预分配物理内存。`legacy` 单独构建完整模块。

测试平板由 FKI 预留 7,424 MiB，其中 1,024 MiB 是旧版共享区。它从访客连续内存上限中扣除。修改用户态或外部模块不会改变开机分区。调整共享区需要独立的 Android 内核启动配置和兼容旧版的恢复入口。减小共享区只能提高访客可用上限，向 Android 归还物理内存还需重新规划内存边界。

桌面启动参数仍为 `cpus=4 cpu_first=4 ram_mb=6000`。XNU 线程绑定 4 至 7 号核，Android 可在这些核上调度其他线程。减少到三核会让 7 号核不再承载 XNU 虚拟 CPU，也会使现有四核验收脚本失去一个数据源。变更前先适配计数，保留相同工作负载与回退入口。

## 选择构建

Metal 插件通过现有共享命令环把命令交给 Linux ARM64 宿主，宿主调用 Metal2Vulkan 和 Turnip。XnuDrm 负责共享映射，XnuDisplay 发布桌面，显示桥把新画面单拷贝到 Anland。Android 内核单独维护。

- **普通模式**直接使用本目录。[手动工作流](../.github/workflows/m2v-ring-probes.yml)的两个任务分别构建 macOS arm64e 插件和 Linux ARM64 宿主。二者应使用同一提交。核对 SOURCE-REVISION 和 SHA256SUMS。
- **B13 实测模式**在解包目录外还原诊断源码。使用 Git、Python 3 和本次[输入清单](../manifests/host-m2v-b13-20261219.json)。在宿主和 macOS 构建机上分别运行以下命令，后续命令在生成的目录内运行。脚本核对补丁前后的文件，源文件变化时停止。后续开发基于普通源码，历史配套在对应的归档提交上还原。

~~~sh
python3 -B tools/gpu-b13/verify-inputs.py
work=$(mktemp -d)
python3 -B tools/gpu-b13/prepare.py "$work/b13"
cd "$work/b13"
~~~

两个模式使用相同入口。在 macOS 26 上使用 Xcode 命令行工具，输出到新目录。

~~~sh
gpu=source/xnulinux/gpu/xnu-m2v-remote
bash "$gpu/build-metal-guest.sh" metal
(cd metal && shasum -a 256 -c SHA256SUMS)
~~~

在 Linux ARM64 上需要 Git、Python 3、curl、C 编译器、Vulkan 加载器和 Rust nightly-2026-11-24。宿主脚本按锁文件构建，固定 [Metal2Vulkan 上游版本](https://github.com/steelbrain/metal2vulkan/tree/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5)。本地已有该 Git 对象时，把仓库目录作为 build-host.sh 的第二个参数。依次覆盖 m2v-vendor-local 并应用 0006 至 0008、Turnip 循环补丁，只有诊断模式再应用 runtime.patch。保留上游许可及项目内各目录的许可文件。

~~~sh
gpu=source/xnulinux/gpu/xnu-m2v-remote
out=$(mktemp -d)
YUDI_HOST_PROFILE=release bash "$gpu/build-host.sh" "$out/host"
bash "$gpu/build-ring-host.sh" "$out/pair" "$out/host/target/release"
(cd "$out/pair" && sha256sum xm2v-hostcall libxnu_m2v.so)
~~~

在 Linux x86_64 上交叉编译时，另装 gcc-aarch64-linux-gnu 和该 nightly 的 rust-src。第一条构建使用 YUDI_HOST_TARGET=aarch64-unknown-linux-gnu，第二条使用 CC=aarch64-linux-gnu-gcc，库目录改为 host/target/aarch64-unknown-linux-gnu/release。实机库额外执行 aarch64-linux-gnu-objcopy --strip-debug。诊断依赖可用 python3 -B tools/gpu-b13/prepare.py --check-runtime "$out"/host/src.*/m2v-vendor-local 验证。

## 复现宿主库

`build-host.sh` 在 Cargo 的 dev 和 release 配置中开启 `trim-paths=all`。每次仍使用独立的 `src.XXXXXXXX` 和输出目录。Cargo 在计算同级路径依赖的标识时消除路径差异，rustc 同时处理二进制里的源码位置。仅在链接后去掉调试信息会留下依赖标识差异。

下面在 Linux x86_64 交叉编译两个独立的 ARM64 发布库。沿用上面的 `gpu` 变量，固定工具链、构建模式和依赖版本。只比较同一模式的两次构建。在诊断源码目录中执行时，去掉循环内校验命令前的 `#`，核对 Cargo 依赖表中的 983 个项目文件。

~~~sh
set -eu
work=$(mktemp -d)
for dir in a second-build; do
    host="$work/$dir"
    YUDI_HOST_TARGET=aarch64-unknown-linux-gnu bash "$gpu/build-host.sh" "$host"
    # python3 -B tools/gpu-b13/verify-inputs.py --arm-host "$host"
    cp "$host/target/aarch64-unknown-linux-gnu/release/libxnu_m2v.so" "$host/full.so"
    aarch64-linux-gnu-objcopy --strip-debug "$host/full.so" "$host/stripped.so"
done
for name in full.so stripped.so; do
    sha256sum "$work/a/$name" "$work/second-build/$name"
    cmp "$work/a/$name" "$work/second-build/$name"
done
~~~

[手动工作流](../.github/workflows/m2v-ring-probes.yml)勾选 `verify_host_repro` 可对普通版执行 ARM64 原生 release 双构建，默认只构建一次。交叉编译与原生构建的标准库和链接器可能不同，不能跨环境要求同一摘要。

历史 B13 诊断版（688268e）在 Linux x86_64 的两次干净交叉构建中，完整库和去调试信息的库分别通过 `cmp`。去调试信息后的 SHA-256 为 `440fa5ce61e012413713aed959f1613104ddcd2ac510168d7352f7a37c2e328b`。历史实机库仍以[实测清单](../manifests/host-m2v-b13-20261219.json)的 `16c45108` 为准。新库尚未上机。

## 访客去重和共享帧顺序

`XnuCpuMetalPlugin.mm` 在同一渲染编码器里省略已成功设置且值相同的管线、单视口、单裁剪框、片段缓冲加偏移和普通片段采样器。多视口或多裁剪框会取消单项记录，内联数据会替换缓冲，带 LOD 的采样会取消普通采样器记录。纹理绑定可能同步 IOSurface，必须保留。相同的绘制参数也不能证明两次绘制等价。协议、绘制顺序和首次资源持有均不变。

`YUDI_STATE_OMIT` 的 `kind=0…4` 依次对应上述五类。按访客进程、类别取 `total` 的最大值再求和，不能把每行累加。首次命中和之后每 512 次记录一次。只看到中途记录时，进程累计值是从进程启动算起的下限。只比较计时窗口时，需要首尾快照。用访客 `log stream --style compact --level info --predicate 'eventMessage BEGINSWITH "YUDI_STATE_OMIT "'` 单独采样。

`xnu.ko` 在原有三个共享槽中先交付最早的同代 READY 帧。发现首个就绪槽后再查之前扫过的槽，防止并发发布导致漏读。保留后续就绪帧和之前在读帧的保护。首次出现积压时，`ordered scanout oldest/newest` 高低各 32 位分别记录最早和最新序号。与 `frames.csv` 实际交付交叉核对，不能仅看最后的 `presented`。桥日志中 `gpu_blits` 和 `sync_fd_sent` 可用于区分已绘制后提交失败和取帧时跳过。

~~~sh
python3 -B tests/test_scanout_order.py
python3 -B tests/test_metal_state_omit.py
python3 -B tools/gpu-b13/verify-inputs.py
~~~

这些检查覆盖真实取帧函数和部分设置函数的本地模拟。实机仍需确认实际加载的新模块和新插件、组合负载、帧序、交互和首故障记录。锁屏静置及等待输入使用 idle。仅在实际提交解锁时切换到 active，避免把等待输入的时间当成卡帧。若首故障采集提前结束，保留原记录，分段结果不得计为一次连续通过。

## 四核解码调度与偏移更新实验

仅用于 B13 候选。保持 `cpus=4 cpu_first=4 ram_mb=6000`，不改访客插件、环协议或上屏方式。在启动宿主前设置环境变量。先单独验证 `coop`，再设置 `YUDI_M2V_TUNE=offset YUDI_M2V_COOP=1` 让两项同时生效。只设置 `YUDI_M2V_TUNE=offset` 可单独观察偏移优化。已运行的进程不会重新读设置，切回默认配置时取消两项设置。

| `YUDI_M2V_TUNE` | 行为 | 检查 |
| --- | --- | --- |
| 未设置 | 原调度、完整绑定 | 建立同版本对照 |
| `coop` | 宿主主线程读到至少 32 KiB 的连续可读区且首条为可直接解码的绘制命令时，把本线程的 `uclamp.min` 临时设为 384。该批次返回时恢复，随后才能处理控制消息或等待数据 | `m2v_coop` 中 `raised` 大于零且等于 `restored`，`errno=0` |
| `offset` | M2V 降低顶点和片段缓冲绑定命令时，如果当前槽仍绑定同一缓冲且只有合法偏移改变，复用现有的偏移更新函数 | 设置 `YUDI_M2V_TRACE=1`，按渲染进程查找 `m2v_offset_only` 首次命中记录 |

`coop` 使用 Linux 的算力提示。384 高于该机小核标称容量 277，低于大核的 832。调度器仍决定线程在哪颗核上运行。该路径只处理默认调度策略、nice 为 0、默认限值且可恢复调度标志的线程。子线程不继承临时提示。缺少接口或能力会停用提示并记录原因。不会提高实时优先级、修改绑核或要求访客逐笔发通知。

`offset` 在 M2V 当前编码器的实表上判断，不跨编码器缓存句柄。换资源、解绑、越界、步幅、内联数据和函数表保留原路径。它省掉同一缓冲在宿主上的重复绑定工作，命令环字节数、提交数和绘制数不变。不要根据相同绘制参数删掉前后状态不同的绘制。

### 独立检查

在上一步的 B13 诊断源码目录中，给 `build-ring-host.sh` 追加 `--model` 构建 `check-decoder-tune`。将检查程序与同次生成的库放到测试目录。下面的命令在目标 Linux ARM64 环境执行，`LD` 和 `LIB` 指向配套加载器和库目录，`TEST` 是独立测试目录，`ICD` 指向同套 Turnip 的清单。检查无需访问访客盘。

~~~sh
cd "$TEST"
export VK_DRIVER_FILES="$ICD" YUDI_M2V_TRACE=1
"$LD" --library-path "$TEST:$LIB" ./check-decoder-tune
unset YUDI_M2V_COOP
for mode in coop offset; do
    YUDI_M2V_TUNE="$mode" "$LD" --library-path "$TEST:$LIB" ./check-decoder-tune \
        "$LIB/libvulkan.so.1" "$ICD" "$TEST"
done
YUDI_M2V_TUNE=offset YUDI_M2V_COOP=1 "$LD" --library-path "$TEST:$LIB" ./check-decoder-tune \
    "$LIB/libvulkan.so.1" "$ICD" "$TEST"
~~~

首次调用核对提示、子进程继承和恢复，缺少调度能力时退出码为 77。其余三次验证命令环、资源切换、偏移越界、清屏读回和行尾填充。清屏不能证明绘制使用了正确的偏移。每项启用前仍需完成[组合验收](B13-DELIVERY.md)，确认真实绘制画面、同批进程的命中记录和共享单拷贝。

### 离线定位前序命令

从源码根执行 `python3 -B tools/gpu-b13/queue_wait.py "$EVIDENCE/yudi-$RUN"`。需要同次采集的 `host.log`、`xt-*.ready` 和 `xt-*.trace`。工具以每笔请求的时钟锚点对齐 Linux 调度，按 60 Hz 预算分组，列出扣除已就绪时间仍超预算的请求。按 PID 和提交区间关联命令汇总，再用请求号、命令缓冲和提交时刻交叉检查。时间重叠不能证明具体某条指令的 GPU 耗时。一个提交区间可能包括其他命令缓冲，短调用也可能达不到记录阈值。

## 离线复核组合验收记录

在原始解包目录中运行。`EVIDENCE` 应包含同一轮的 `yudi-$RUN/` 与 `xnu-native-e2e-test/first-fault/$RUN/`，`SESSION` 是对应 `baseline.log` 中的启动会话名。输出到新的私有目录。

~~~sh
python3 -B tools/gpu-b13/frame_gaps.py "$EVIDENCE" --run "$RUN" --session "$SESSION" --output "$REPORT"
~~~

报告按显示桥的唯一帧序号统计共享单拷贝、帧间隔和两段 Safari 的交付率。JSON 和 CSV 可能包含设备事件，仅在本地保存。该工具不启动设备、不生成负载，也无法判定面板刷新率。调度和窗口归因、五个采集脚本的组装以及综合评分已纳入[组合验收流程](B13-DELIVERY.md)。

## M2V 绘制批次

本轮改动位于诊断构建的 [runtime.patch](../tools/gpu-b13/runtime.patch)，只改 M2V 的命令生成，保留已有 Metal 插件和共享单拷贝路径。

- 同一编码器按图形管线身份和完整颜色附件格式重用颜色映射。除当前项外最多保留 4 项。回放从空表开始。所有管线校验、绘制和依赖记录照常执行。
- 在一次绘制内，先按原有 Vulkan 状态检查过滤无变化的绑定，再将连续的顶点槽位合并。每条命令最多 4 槽。遇到间隔、逆序、重复槽位或绘制边界就分开。保留每个槽位的缓冲、偏移和动态步长。
- 相同的绘制参数可能读取不同顶点。压力页的半透明填充、曲线、叠加和模板操作对顺序敏感，不以参数重复为依据删绘制。

在主仓根目录执行以下命令。$host 指向上文交叉编译的诊断输出，必须只含一次构建的源码目录。

~~~sh
python3 -B tools/gpu-b13/prepare.py --check-runtime "$host"/src.*/m2v-vendor-local
python3 -B tools/gpu-b13/check_batch.py "$host"/src.*/m2v-vendor-local
python3 -B tools/gpu-b13/verify-inputs.py --arm-host "$host"
python3 -B tools/gpu-b13/queue_wait.py "$EVIDENCE/yudi-$RUN" > queue.json
~~~

`dominant_batches` 按进程和批次去重，使用提交记录的 `uid` 关联 GPU 时间戳。`inputs` 是整批输入，`contained` 只统计完整落入排队区间的已记录命令段。GPU 采样有限，缺失项不能当作零耗时。`top` 最多列出四个耗时最高的编码器，附件和着色器指纹无法单独确定页面元素。

`recording` 取每个进程和线程最后一条完整的 `m2v_batch11` 累计值。`reused` 统计免重算次数，`saved` 为变化槽数减实际绑定调用数。首次绘制及每 16,384 次绘制记录一次，计数包含采集窗口外的工作，不能直接换算每帧节省时间。

## 验证与边界

- 在原始解包目录运行 bash tools/gpu-b13/check.sh，用 C、C++17、Python 3 和 Rust 做命令与重试分支测试。摘要核对只证明输入一致。两者均不能替代实机。
- 从同一原始解包目录获取 [显示桥](../tools/build-host-display.sh) 与[访客驱动](../.github/workflows/hosted-kernel.yml)。实测 B13 重编 XnuDisplay，复用已核对的 XnuDrm 对象。别替换单独一端，保留经验证的配套与可恢复工作盘。
- [组件工作流](../.github/workflows/ci.yml)导出源码和验收工具。手动运行[安装包工作流](../.github/workflows/install-kit.yml)时可选 `graphics = b13`。设备配置、SDK、系统磁盘、原始日志和媒体均不随包分发。
- 组合负载见[验证说明](VALIDATION.md)。B13 连续交付 4149 个共享单拷贝新帧，两段 4K Main10 分别观察到 449 和 455 个 x420 帧，42378 笔 GPU 提交全部退役。锁屏解锁出现 4 次可恢复告警。两个 Safari 窗口期的桥交付率为 6.792 和 9.856 FPS，前版为 7.004 和 9.433。未证明整体提速或物理面板呈现率。多层合成切换有约 3.18 秒空档，旧访客关机异常与高负载复位恢复未闭环。
