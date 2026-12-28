# 独立桌面的八核边界

**当前版本可直接试用模块参数 `cpus=8 cpu_first=0 park_secondaries=0`，不需要换内核。** 只作显式候选，保留 `cpus=4 cpu_first=4` 的已运行配置。不要另给访客内核追加 `cpus` 或 `cpumask`。八核上限与实际八核启动分开验收。

| 访客数与首核 | 实际 Linux 核 | 默认监控线程 | 当前结论 |
|---|---|---|---|
| 4、4 | 4–7 | 0 | `a7d81682` 的实测对照。日志确认 4 个处理器注册，3 个辅助线程启动，[现有探针](REC-CPU.md)确认 4–7 绑定 |
| 8、0 | 0–7 | 7 | 已确认源码、二进制容量和物理核映射。引导核落在小核，全部核心与 Linux 共享。[八核桌面](REC-CAPACITY.md)已实测注册、绑定和线程进展 |
| 7、1 | 1–7 | 0 | 仅为排查宿主中断延迟的理论对照。未接入启动器和现有绑定验收，不作为自动降级 |

## 为什么不必改 FKI

1. [宿主模块](../source/xnulinux/xnu-ko/xnu_main.c) 将逻辑号 `c` 直接映射到 `cpu_first+c`。装载任务绑定首核，辅助线程逐核绑定。它按在线总数截断请求。发现同槽、在线缺口或创建线程失败还可能缩减数量。最后一种发生在创建设备树之后，不能把早期 `XNU CPUs` 当作最终数量。请求 8、1 只能得到最多 7 核。
2. 在本机 Linux 启动记录中，物理 MPIDR 低 16 位从 `0x0000` 至 `0x0700`，步长 `0x100`。[ABI](../source/xnulinux/xnu-patches/include/linux64_abi.h) 和 [切换代码](../source/xnulinux/xnu-ko/world.S) 按 Aff0 和 Aff1 各低 4 位取槽，得到 0、16、32、48、64、80、96、112，均不同。256 个槽容纳中断和保存区指针，16 组线程、运行状态和寄存器保存区按逻辑号索引。8 组 EL0 性能计数按逻辑号取模，不能拿物理槽索引。
3. [FKI](../source/xnulinux/fki-ko/fki_mod.c) 的备用栈按每个 possible CPU 分配，休眠线程及 IPI 占用标志按 `NR_CPUS` 索引。构建为 32 核、SMP、可抢占，能容纳物理核 0–7。空闲核经 `wake_up_process` 唤起，忙核经异步 IPI，Linux64 在抢占回调、空闲及自旋让渡中交还 Linux 执行权。CPU 0 没有专用核的硬性条件。
4. [XnuCPU](../source/xnulinux/kexts/XnuCPU/XnuCPU.cpp) 读取设备树 `reg`，经 `ml_get_cpu_number` 转为逻辑号并逐个注册。等候引导核的列表容量为 64。真正上限来自访客内核。当前 BCM2837 的 `_ml_parse_cpu_topology` 默认数量为 8，CPU 表 1024 字节、每项 128 字节。装载器把每个核的 `cluster-type` 都写成 `P`，当前访客统一使用引导簇类型，四核对照只见一个处理器集。八核不能据此推断有大小核感知或等量提速。

## 宿主争用和验收

CPU 0 按这版模块设计注释承担较多设备中断，访客执行中存在屏蔽中断的时间段。默认 `monitor_cpu=-2` 选首个未用核，全占时选最后一核。监控、输入、网络、声卡、GPU 和 Linux 调度都有可能与访客竞争。即使打乱顺序，8 个不同物理核仍没有空余核，还需同步更改绑定、唤醒、IPI 目标和验收。先沿用线性映射。

上线前必须见到 `online=0-7` 且进程允许首核。运行后关联同次启动的 8 个注册、引导线程 0、辅助线程 1–7、宿主实际绑定和访客 `hw.ncpu=8`。保留中断进展、输入响应、音频断续、首帧及休眠恢复结果。检查 `schedstats` 是否可用，现有对照为 0，无法给出排队比例。若实际绑定不全、启动失败或宿主长时间无响应，回到已留的 4、4 组合，不在运行中重绑。八核实际延迟与能耗仍待确认。

## 离线复核

[脚本](../tools/boot-menu/cpu-core/audit.py) 需要 Python 3.9 以上、`aarch64-linux-gnu-nm` 和 `llvm-nm-21`。将 `KIT` 指向**待审计版本**的目录，包含 `installer/` 和 `prepared/`。`CONTROL` 指向已运行的四核版目录。`KC` 是两套完整包应使用的同一 `guest/kc.bin`，`LINUX_BUILD` 指向配套 FKI 的 `build-out/common`，`KLOG` 指向对照机一次完整启动的内核日志。缺少物理引导行、混入多次启动或注册失败时，无法确认核数。

```sh
D=tools/boot-menu/cpu-core
python3 -IB "$D/audit.py" plan "$KLOG" 8 0 \
  --image "$KIT/installer" "$KC" "$LINUX_BUILD" --prepared "$KIT/prepared"
python3 -IB "$D/audit.py" registered "$KLOG" 4 4 \
  --image "$CONTROL/installer" "$KC" "$LINUX_BUILD" --prepared "$CONTROL/prepared"
python3 -IB tests/test_fox_cpu_core.py -v
python3 -IB tests/test_fox_cpu_core_stage.py -v
```

`plan` 只利用物理记录投影。`--image` 与 `--prepared` 一起使用时，[打包核对](../tools/boot-menu/cpu-core/staged.py) 从 `candidate.conf` 找到完整归档，核对 `start.sh`、`sha256.installed` 清单和全部文件，沿 `start-main.sh` 找到 `boot-probe.sh` 实际执行的 `insmod`。拒绝差分包、重复成员、桌面参数不符和模块或 KC 被替换。支持当前已审阅的启动脚本结构，未执行包内代码。只临时写出包内 `modules/xnu.ko` 与 `firmware/kc.bin` 做二进制分析，结束后自动清理。

**此前只查安装器底板的记录不能用作加载证明。** `installer/modules/xnu.ko` 为 `3fbe1c27`，中间层 `installer/rec-radio/modules/xnu.ko` 为 `2f70ba16`，最终 `installer/rec-wlan/xnu.ko` 为 `16f98f36`。两份完整包内实际模块均与最后一层文件、`route-host.json` 两处记录和原构建输出匹配。已用包内模块检查参数、CPU 数组和 13 个 FKI 接口版本，使用包内 `65cd6ba2` KC 核对 `d45b3008` 的 XnuCPU 代码段与 `f9d26eb3` 访客内核的 7 段例程。这个核对能确认整包打算加载什么，无法单独确认运行中的设备已切换到该包。

保留原 `out/rec-cpu-core/plan.json` 追溯底板误判。以 `out/rec-cpu-core/staged/` 内的 `control.json`、`desktop.json` 与 `verified.log` 为首次整包证据。对照包有 81 个文件，桌面与恢复均用 4、4。第一份八核候选有 82 个文件，桌面改用 8、0，安装与恢复仍用 4、4。后续改包须重新指定 `--prepared` 和配套 `--image`，按实际启动器摘要区分各轮。四组[打包反例](../tests/test_fox_cpu_core_stage.py)覆盖错包、重复参数、替换文件、清单不符和非完整归档。

拿到新日志后用 `registered "$KLOG" 8 0`，再配合现有绑定探针和访客核数回执。`XNU CPU starts on Linux CPU` 行依据 `cpu_fn` 源码实际打印访客逻辑号，不能单独判定 Linux 核。四核日志已通过 4、4 核对，按 8、0 读取被拒绝。四组[合成用例](../tests/test_fox_cpu_core.py)覆盖槽冲突、数量截断、辅助核缺失、处理器集重号和启动失败。证据保留在 `out/rec-cpu-core/`，不包含私人日志内容。本轮无刷写、设备访问或内核修改。

## 同一窗口观察宿主和中断

原四核日志没有逐核 IRQ 快照，不能事后补出与八核可比的基线。下一次观察用[配对生成器](../tools/boot-menu/cpu-core/pair.py)直接复用 [read-cpu.sh](../tools/boot-menu/read-cpu.sh) 的身份核验、线程计数、两次快照和一次等待。它将[计数逻辑](../tools/boot-menu/cpu-core/progress.awk)插入原有两段 awk。目标端不需要 Python，没有额外进程、临时文件、轮询或绑核操作。保持原脚本可用。

```sh
mkdir -p out/rec-cpu-core/pair
python3 -IB tools/boot-menu/cpu-core/pair.py > out/rec-cpu-core/pair/read-cpu-pair.sh
python3 -IB tests/test_fox_cpu_core_pair.py -v
```

在两个配置各自已有的同种场景中，将生成脚本按[原采集方法](REC-CPU.md)单次送给 REC 的 `sh -s -- 2`，无需再运行普通版。时间参数为 1–5 秒，两边取同一值。每份日志只能覆盖一次启动和同一个会话。勿跨启动直接相减累计值。先看 `REC_CPU_RESULT` 确认实际绑定，再看 `REC_CPU_PAIR state=paired`。按 `interval_ms` 归一化计数，比较相近画面和操作下的宿主进展。

| 输出 | 可以判断 | 不可推断 |
|---|---|---|
| `REC_CPU_TASK` | 既有 host、bridge、native 和渲染线程是否得到执行，`run_ns` 为执行时间增量 | 当前 `schedstats=0` 时 `wait_ns=NA`，空闲线程零进展不代表卡死 |
| `REC_CPU_IRQ` | 每核的 `arch_timer`、其余编号中断 `other_numbered`、IPI 总数。`resched` 和 `calls` 已包含在 IPI 内。优先对比 CPU 0 与其他核心 | 计数不标明到达或服务时间。其他编号中断不专属 USB、屏幕或网络。同号同类 IRQ 被复用也无法识别 |
| `observer_excess_ms` | 原等待前后的 `/proc/uptime` 差减掉计划等待，粗略反映采样者多久才恢复运行 | 包含命令开销、调度和可能的休眠时间，时钟分辨率约 10 毫秒。单次偏差不等于应用、输入或 IRQ 延迟 |
| `cpu_some_us` | CPU PSI `some.total` 差值，反映系统中存在可运行任务等待的累计压力。缺失或倒退给出 `NA` | 不是某个线程等待的总时长，不能直接定位争用双方 |

本版 5.10.272 的 `kernel/irq/proc.c` 输出编号 IRQ，`arch/arm64/kernel/smp.c` 将隐藏的 IPI 单列，IPI0 是重新调度、IPI1 是函数调用，最后给出 `Err`。`irq_errors` 为该计数的增量。计数为零和采样缺失分开处理。若表头、行集合、计时器类别、计数单调性或会话不符，脚本退出 2 且不输出逐核增量。内核日志不完整时，不能用本脚本代替访客注册验收。

六组[合成回放](../tests/test_fox_cpu_core_pair.py)覆盖 4 与 8 核、BusyBox、无调度等待数据、缺行、计数倒退、缺失 PSI、跨重启拒绝及等待边界。记录在 `out/rec-cpu-core/pair/`。本轮没有在设备上运行或制造负载。
