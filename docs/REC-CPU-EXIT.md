# 独立桌面退出与内存归还

**先核对同一次启动的停机、线程退出和卸载记录，再决定是否重启访客。** `exit_complete` 只代表已观察到这几步。下一次启动仍要经过原有菜单和前置检查。其他结论都应保留现场，不要强行卸载模块或切换工作盘。

## 四核 1506 的结果

主会话在正常退出前后各取一次快照。四核桌面 `a7d81682` 在运行时有引导线程、三个辅助核和监控线程。`xnu.ko` 的 `coming` 状态符合这个实现，模块初始化会留在访客里。停机后出现以下同轮证据。

- 内核先报告 `guest halted, run ended`，然后报告 `run ended by stage hook`。装载进程和监督进程都以 0 退出。原清理脚本报告 `YUDI_GUEST_HALTED` 和 `YUDI_RECOVERY_RETURN status=0`，会话状态为 `returned`。请求至记录返回的采样窗口为 11.12 秒。
- 原有六个工作进程都已不在，相关内核线程从 4 减到 0。`xnu`、`yudi_scanout` 和 `yudi_dma16` 均已卸载，固件路径已脱离 REC 版本，运行目录与本轮信号跟踪目录已清除。
- FKI 原持有 7936 MiB。停机前有一个 16 KiB 借用页，`wait_mask=6` 表示 DMA 和 GPU 两项都在等待，`failed=0`。退出前后 `MemFree` 增加 8,780,312 KiB，`MemAvailable` 增加 9,748,124 KiB。这些值无法逐段证明实际归还量。
- 另一对驻留采样中，50 GB 工作盘的驻留量上升 255,100 KiB，270,733,456 字节文件的驻留量未变，系统匿名页减少 787,244 KiB。它们只含采样时间和文件大小，没有会话 ID，不能替代退出回执。

## 八核实机退出

八核配套 `648afaff` 与 `4f7b4bfc` 先后正常退出，均有 HALT、阶段返回、装载和监督进程正常退出、线程和模块消失的记录。两次 `exit_complete`，空闲量分别增加 8951308 和 8897720 KiB。前者的停机采样窗口为 19.30 秒，驻留样本缺 `AnonPages`。后者的原始记录只有起止时间、HALT 和成功返回，未写入判读器所需的请求标记。两次均不能作逐段回收量证明。新小块候选已进入桌面，尚未实测其退出。

四核 12103 的历史异常记录里也有 `worker_exit exit_code=0` 和 `run ended by stage hook`，同轮却出现无法处理的访客故障，没有正常 HALT。更早的一份正常停机记录有 `YUDI_GUEST_HALTED`，但没有同轮身份与线程快照。两份单独记录均无法证明可重新启动。

## 为什么多核心要分别检查

- [Linux64 休眠与退出](../source/xnulinux/xnu-ko/xnu_main.c)中，空闲核可在 FKI 睡到下个计时器，单次上限 20 毫秒。低占用、锁屏静止或线程正在睡眠都不能认定为退出。唤醒用 [FKI 的待机唤醒和 IPI](../source/xnulinux/fki-ko/fki_mod.c)。休眠恢复时是否正常响应仍需单独观察。
- 正常 HALT、故障和部分退出路径共用 `stop_run`。引导核挨个唤醒并等待辅助核，每核最多 500 次、每次 10 毫秒，然后仍然同步调用 `kthread_stop`。四核对应 3 个等待点，八核对应 7 个。35 秒只描述轮询预算，不能当作保证退出的时限。`CPU did not leave XNU in 5 s` 应单独保留为故障。
- [辅助核会合](../source/xnulinux/fki-memory/host-service.h)后才标记 `stopped=1`。这时 [DMA-BUF 与 GPU 围栏](../source/xnulinux/fki-memory/host-loan.h) 仍可持有模块引用。`wait_mask` 中 2 表示 DMA，4 表示 GPU，0 也不能单独证明已释放。[停止后的借页处理](../source/xnulinux/fki-memory/host-exchange.h) 可直接确认已完成的借用，无需等访客继续运行。正常交换计数 `grants-returned` 不足以判定泄漏。
- [内存装配补丁](../source/xnulinux/fki-memory/xnu-ko.patch)在 `xnu_release` 中调用 [yudi_ram_release](../source/xnulinux/xnu-ko/fki_extents.h) 逆序归还各段。脚本核对卸载结果，不把系统整体内存差值当成逐段回执。

## 一次采集与判读

沿用[只读 CPU 采集通道](REC-CPU.md)。在桌面已显示时，以及操作员按原流程退出并返回菜单后，分别将 [read-exit.sh](../tools/boot-menu/cpu-core/read-exit.sh) 作为 `sh -s` 的标准输入执行一次。按顺序在电脑保存为 `before.log` 和 `after.log`。采样不请求停机、不调用菜单、不读屏、不绑定线程、不等待或修改模块。请在切换版本或重启平板前取第二份。快照包含会话身份，原始文件只在本机保留。

```sh
D=tools/boot-menu/cpu-core
python3 -IB "$D/exit.py" before.log after.log
python3 -IB tests/test_fox_cpu_core_exit.py -v
```

如有带时间的手动停机记录，可再传 `--stop stop-request.log`。若同时保留 `REC_FILE_CACHE` 与 `/proc/meminfo` 的两份驻留快照，可附 `--resident residency-live.log residency-return.log`。判读器只接受前一份在请求之前、后一份在返回之后且文件大小集合不变的样本。旧版孤立记录只用 `--history FILE` 说明证据。

| 返回状态 | 含义 |
|---|---|
| `guest_present` | 访客装载线程与模块都在。无法区分空闲、正常工作或停滞 |
| `fault`、`halt_unconfirmed` | 有明确故障、请求重启或缺少本轮正常停机记录 |
| `partial_exit` | 已有 HALT，装载或内核线程仍在，或借页处理尚未记录会合 |
| `residual` | 仍有模块、借页状态、工作进程、运行目录、选择操作或固件路径残留 |
| `missing_baseline`、`incomplete`、`unpaired_history` | 缺少完整前后证据或身份不一致。采集器达到日志上限时可能只保存 HALT，缺少后续 hook 也按证据不足处理 |
| `exit_complete` | 同一启动、版本和工作进程的前后记录完整，主动退出路径已结束。仍要通过原始启动检查 |

[判读器](../tools/boot-menu/cpu-core/exit.py) 仅对 `exit_complete` 返回 0，其他结果返回 2。现版[采集脚本](../tools/boot-menu/cpu-core/read-exit.sh)读取 `/data/adb/yudi-native` 下的回执并核对四个模块。旧三模块采样缺少 `yudi_gpu`，不能据此判定本轮已退出。新旧目录下的固件路径或切换标记仍在时，也不能判定退出完成。

这项检查只覆盖已观测到的模块、工作进程、内核线程和会话状态。磁盘完整性需要另行核对。实际[清理流程](../tools/gpu-native/launch/yudi-recovery.sh)与[停机命令](../tools/gpu-native/launch/yudi-stop.sh)由当前运行包提供。

离线结果保存在 `out/rec-cpu-exit/`。`control-verified.json` 是本次四核成对结论，`history-fault.json`、`history-halt.json` 是历史证据边界。五组[测试](../tests/test_fox_cpu_core_exit.py)覆盖四核、八核 BusyBox、PID 与启动身份不符、半退出和借页残留，使用合成文件并自动清理。
