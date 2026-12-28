# 橙狐独立模式的四核与宿主调度

**实机基线的四个访客执行线程分别绑定 Linux CPU 4、5、6、7。** 这四颗核仍可运行宿主线程。[八核独立桌面](REC-CAPACITY.md)已实机进入桌面，0–7 核均有执行进展，尚未做同负载性能对照。

## 已有实机结果

2026-12-27，yudi 橙狐独立模式，普通静态桌面。两次采样的系统启动时间为 1298.69 和 1301.05 秒。CPU 0–7 在线，XNU 参数为 `cpus=4 cpu_first=4 park_secondaries=0`。下表均为 Linux 线程数据，包含同一线程中的宿主工作。

| 线程 | 两次亲和范围 | 两次末次运行核 | 2.36 秒内累计运行时间增量 |
| --- | --- | --- | ---: |
| 访客启动线程 `insmod` | 4 | 4 → 4 | 462.81 ms |
| 访客辅助核 `xnu-cpu` | 5 | 5 → 5 | 442.67 ms |
| 访客辅助核 `xnu-cpu` | 6 | 6 → 6 | 393.25 ms |
| 访客辅助核 `xnu-cpu` | 7 | 7 → 7 | 285.39 ms |
| `xnu-monitor` | 0 | 0 → 0 | 0.97 ms |
| B13 服务端主线程 | 0–7 | 7 → 7 | 0 ms |
| 显示桥主线程 | 0–7 | 7 → 7 | 2.76 ms |
| 原生显示主线程 | 0–7 | 7 → 7 | 0.54 ms |
| 18 个渲染主线程合计 | 均为 0–7 | 17 个 7 → 7，1 个 5 → 7 | 348.34 ms |

本次未观察到线程增减。`last_cpu` 只代表最后一次调度的位置，即使本段没有获得 CPU 时间也可能仍为 7。四个访客线程都有执行增量，无法从两个采样点判断它们同时执行多久。设备的 `schedstats=0`，排队时间缺失。不能推算压力下的争用比例、帧率影响或分核收益。

渲染主线程各获得 1,703–1,713 个调度片，合计 30,758 个。按采样间隔折算，每个主线程平均约 1.38 ms 获得一次调度。[解码入口](../source/xnulinux/gpu/xnu-m2v-remote/server.c#L169-L176)在共享环为空时调用[退避等待](../source/xnulinux/gpu/xnu-m2v-remote/ring.h#L115-L131)，从 10 µs 开始，每次翻倍，最后稳定在 1.28 ms。该周期和观察值接近，尚未证明这些调度片全部来自空环。下一次有负载采集时先对齐现有 `xt_idle`、发布和消费记录。只有渲染线程已可运行却被推迟执行，才值得单独实验宿主绑核。

## 如何只读核对

橙狐已进入独立桌面，电脑已连接目标平板。使用能直接运行 `adb` 的 POSIX shell，先将 `ANDROID_SERIAL` 设为 `adb devices` 中目标平板的序列号，再在仓库根目录执行。

```sh
adb -s "$ANDROID_SERIAL" exec-out sh -s 2 < tools/boot-menu/read-cpu.sh
```

数字为两次采样之间休眠的秒数，默认 1，可选 1–5。脚本从标准输入执行，只把结果送回电脑，不安装文件、不启用调度统计、不改 CPU 参数。使用实际 `uptime` 差值计算区间，采集本身需要时间。

* `REC_CPU_RESULT binding=4,5,6,7` 表示两次快照均满足四核映射，且关键进程未换代。出现 `unconfirmed` 或 `REC_CPU_INCOMPLETE` 应先查看缺失项。不要据此直接改绑核。
* `binding=0,1,2,3,4,5,6,7` 对应八核候选。`progressed` 统计两次快照间有执行增量的访客线程数，不能证明同时执行。
* `allowed` 是线程可用的 CPU 范围。`overlap=yes` 仅表示第二次快照中允许使用访客所绑定核心中的至少一颗。`main=1` 为进程主线程。其他线程仅在计数增加或掩码变化时列出。
* `run_ns` 为执行时间增量，`wait_ns` 为可运行队列等待增量，`slices` 为调度片增量。统计不可用时为 `NA`。`ticks` 保留用户态和内核态时钟节拍增量。各线程等待时间会重叠，不能直接相加当成一帧的延迟。
* `renderers` 仅统计两次均存在、身份匹配的渲染主线程。`new_tasks` 和 `gone_tasks` 标记两次快照间的变化。仅匹配 PID、TID 与启动时刻一致的任务。两次采样之间创建又退出的线程无法观测。

## 与启动实现的关系

* [启动前检查](../tools/device-launch/fki-budget.sh)已覆盖八核在线条件。只在开机时检查无法发现后续热插拔。[访客启动命令](../tools/device-launch/boot-probe.sh)选择四个虚拟核，从 CPU 4 起。
* [XNU 装载器](../source/xnulinux/xnu-ko/xnu_main.c#L790-L810)把加载模块的线程绑定至启动核，在线核数量或 MPIDR 异常可缩减核数。[辅助线程创建](../source/xnulinux/xnu-ko/xnu_main.c#L1818-L1823)使用 `lcpu(c)`。早期日志 [XNU CPU starts on Linux CPU](../source/xnulinux/xnu-ko/xnu_main.c#L462)打印的是局部编号 `c`，不能把 1、2、3 当成物理核编号。
* 检查沿用[独立会话的进程身份](../tools/boot-menu/frames.sh)和[既有四核探针](../tools/gpu-b13/combo/abc/diag/vcpu.sh)的计数方式，加入 `Cpus_allowed_list` 和各线程的 `schedstat`。依据[实际子进程参数](../source/xnulinux/gpu/xnu-m2v-remote/hostcall.c#L141-L149)识别渲染器，无需 Android 应用或根据动态加载器名称猜测。B13 的 [coop](GPU-B13.md#四核解码调度与偏移更新实验) 仅临时提示算力需求，本次未核实其是否触发。
* 现场使用首版脚本 SHA-256 `a9d1541027ea5526a7a43c03009f7db2f9aaec6460e234e0246d08d297d0a20e`。当前[工具](../tools/boot-menu/read-cpu.sh)另核对原生显示程序路径、渲染器父 PID 参数及计数格式。新增条件仅通过离线模拟，未重跑实机。运行 `python3 -B tests/test_fox_cpu.py` 可执行 12 个用例，含 BusyBox 环境、旧会话、缺核、错绑、PID 复用和缺失统计。BusyBox 未安装时会跳过对应两项。
