# 关机时 PID 1 数据访问异常

本轮只分析 `fd25f84d`、26B123 KC `65cd6ba2` 的一次关机。已证实 Linux64 返回用户态时会漏查处理期间新到的挂起请求，候选修正这个窗口。**尚无证据证明这次 SIGBUS 一定由该窗口触发。** 没有改动设备、运行包或关机策略。

## 证据与边界

[事件核对](../tools/boot-menu/cpu-core/halt/incident.py)只匹配 9149 至 9167 秒的时间窗，将已有 13 个栈地址、偏移和实际 `com.apple.kernel` 符号逐一比对。原日志留在本机。下表是内核记录时刻。

| 秒 | 观测 |
| --- | --- |
| 9165.418653 | launchd 以 PID 1 调用 reboot，选项为 0x8 |
| 9165.701681 | 第二轮 `proc_shutdown(FALSE)` 已走到 `continuing` |
| 9165.701689 | 开始系统卷卸载 |
| 9165.701702 | 开始卸载 Data |
| 9165.877382 | PID 1 退出，信号 10 |
| 9165.877514 | 内核 panic |

`continuing` 到 Data 卸载开始相隔 21 微秒。从 Data 卸载开始到记录退出相隔 175.680 毫秒。日志没有首次数据异常时间、故障地址、所属映射和 `vm_fault` 结果，不能据此认定 APFS 或磁盘损坏。

- 实际 `proc_shutdown` 在第二轮调用 `task_suspend_internal(proc_task(initproc))`，不检查其返回值。首次挂起时 `place_task_hold` 调 `task_hold_locked` 和 `task_wait_locked`。后者跳过正在关机的当前线程，其余线程调用 `thread_wait(FALSE)`，等待离开 CPU，仍允许在线程队列中。任务暂停计数已为正时还可直接返回。没有本次返回码或其他线程的驻留证据。
- `thread_hold` 首次挂起经 `thread_set_apc_ast` 对线程设置 `AST_APC`。如果线程在另一 CPU 上运行，还会发起 `cause_ast_check`。处理器接收通知可能晚于线程挂起位的设置。`ast_taken_user` 先形成处理快照，再开启虚拟中断，此时处理器可处理新送来的通知。原生 `locore.s` 在处理后回到 `check_user_asts`，原 Linux64 返回路径只处理一轮。
- 这次 `sleh_synchronous + 1228` 对应 `inspect_data_abort` 后调用 `handle_user_abort`。异常进入 `exception_triage`，返回路径抵达 `ast_taken_user + 240`，正是调用 `bsd_ast` 的返回点。同一轮先处理 BSD 信号、后处理线程挂起。若 SIGBUS 已在首个快照内，后续补查不能消除它。该顺序保持原样。

## 独立候选

[补丁](../tools/boot-menu/cpu-core/halt/linux64-user-ast.patch)只改 `osfmk/arm64/sleh.c` 的 `linux64_thread_bootstrap_return`。首次仍调用 `ast_taken_user`。处理器可能已迁移，每轮返回都先重新屏蔽虚拟中断，再读当前 CPU 的待处理位以及本线程的 `AST_APC`。有新工作就交回原处理器逻辑。退出检查后才计入用户时间并恢复用户上下文。未改 `thread_wait`、APC/BSD 顺序、信号投递、卸载或 panic，也未改快速读时钟向量。

[单文件重放](../tools/boot-menu/cpu-core/halt/replay.py)从 `out/kc-source-1r38lndr` 的对照源提取 `sleh.c`，在临时目录只重放主仓 0017、0019 涉及该文件的段。结果必须与 `out/ports-20261212/kc/out/k27/xnu/osfmk/arm64/sleh.c` 的完整 SHA-256 一致。对照树本身不用于符号化实机崩溃。

实际符号取自 `out/rec-airfix-1228/native/guest/kc.bin`，并与 `out/rec-accept-1228/installer/kernel/kernel-k27.macho`（`f9d26eb3`）核对。现有 arm64e 对象中该函数的 184 条指令与运行 KC 一致，校验时仅排除 44 个重定位的立即数字段并逐一核对直接调用目的。新对象对应 191 条指令，两个回跳都回到同一个 AST 入口。

## 本机复现

需要上述只读源、已生成头文件和 `sleh.o.json`、Clang 与 LLVM 21、Python Capstone、GNU patch 和可用 UBSan 的主机 C 编译器。以下命令均在唯一主仓根执行。目标子目录必须尚不存在。没有本机事件记录时可以只执行第一项。

```bash
h=tools/boot-menu/cpu-core/halt
o=out/rec-halt-offline
nice -n 15 python3 -B "$h/replay.py" --check-paths "$o/check-new"
python3 -B "$h/incident.py" private/independent-1227/fki-extents-1228/stopped/*kernel.log \
  out/rec-small-live-1228/paired-stack.log
```

[回放测试](../tests/test_rec_halt_ast.c)编译实际改动前后的函数片段，调度器和通知使用合成事件。10 项通过，含原实现两种遗漏、CPU 迁移、延迟挂起、连续追加任务及先收到信号时不会吞掉信号。两个不同长度的临时路径产出逐字节相同的 arm64e 对象，SHA-256 为 `4aa603fb7cac9701c44e6bdbb4b16242b64210e5689e46696a5575fc61aef7c3`。旧编译参数有四条可选目录不存在警告，原 `sleh.c` 有一条未使用变量警告。对照输入的内核版本、待办条件或布局发生变化时应重新核对。

本地保留 `out/rec-halt-offline/{incident.json,repro/result.json,repro/sleh.o,repro.log,SHA256SUMS}`。仅验证到单文件和合成事件，未链接或启动新 KC。后续应在同一关机会话记录 `task_suspend_internal` 返回值、发起关机线程与故障线程是否相同、异常发生时本线程挂起位和 `vm_fault` 返回码。若信号在挂起前就已产生，应继续排查最初的数据访问失败。
