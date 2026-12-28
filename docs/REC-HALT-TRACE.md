# PID 1 关机异常取证

目标是区分挂起调用是否返回、执行关机与发生异常的是哪条线程，以及用户态数据异常能否归到直接调用的 `vm_fault`。本版针对 [fd25f84d 关机记录](REC-HALT.md) 的 `65cd6ba2` 基线。已有日志没有本页的标记，不能据此补填历史返回值。

**已由三个 arm64e 取证对象增量链接独立 K27 和访客 KC，并在本机重放。** 仍未刷写、关机或测量时延。诊断补丁独立使用，不能同时套用上一轮 AST 补查补丁。它不重排信号、不跳过卸载、不吞掉 panic。

## 记录位置

[生成器](../tools/boot-menu/cpu-core/halt/trace/project.py)要求三个源文件逐字节匹配锁定输入。此补丁本身就是实验开关，默认路径不应用它。

- `kern_shutdown.c` 沿用原关机 CAS。只有取得本次关机所有权的调用才开始发布阶段。挂起调用前取 `thread_tid(current_thread())`，返回后保存其实际 `kern_return_t`，随后在系统卸载前后更新阶段。每次采用 release 发布，读取时采用 acquire。没有新增等待、分配、循环、文件访问或锁。挂起与开始系统卸载之间不加打印。
- `sleh.c` 在 `handle_user_abort` 进入时取阶段。已开始关机时同时取当前线程的 `AST_APC` 位。仅在原直接调用点记下 `vm_fault` 的返回值。只有 PID 1 的 EL0 数据异常走到最后的 `exception_triage` 前才输出一条 `F`。正常返回、已妥善处理的故障、其他进程、取指异常及更早终止的特殊分支不产生此记录。正常运行仍多一次阶段读取，失败时的打印也可能改变异常后的时序。
- `kern_exit.c` 在 `initproc` 实际进入致命退出路径时输出 `R`。系统卸载若正常返回也输出一条 `R`，这两个出口共用 `kern_shutdown.c` 内同一份记录。退出线程按实际 ID 核对，不能先假定它就是访问内存失败的线程。

不输出进程参数、地址、寄存器、文件路径、磁盘标识或密码。线程号只在单次启动内关联。原始内核日志仍含其他私人内容，仅在本机按一次关机会话截取，不能对外提交。

## 如何判读

| 阶段 | 采样位置 |
| --- | --- |
| 0 | 本次关机阶段尚未发布，入口 APC 未采集 |
| 1 | 已取得关机所有权，尚未开始挂起调用 |
| 2 | 调用 `task_suspend_internal` 前至其结果发布前 |
| 3 | 结果已发布，尚未开始系统卸载 |
| 4 | `vfs_unmountall(FALSE)` 调用前至返回后的阶段发布前 |
| 5 | 系统卸载调用已返回，不能证明所有卷都卸载成功或虚拟机已停妥 |

`F` 的 `begin` 和 `end` 分别是进入用户异常处理器及准备交给异常分发器的阶段。两者不同说明处理跨越了该边界。它们无法反推出 CPU 首次发出访问的时刻，阶段 4 也不区分具体卷。`apc` 的两个数字是这两处的待处理位。1 表示当时置位，0 表示未见，入口为 2 表示未采集。待处理位与是否已进入挂起等待是两回事。

`R` 的 `owner` 是发起挂起调用的线程，`tid` 是当前报告线程。`reason=0` 只说明系统卸载调用返回，`1` 是 PID 1 的 SIGBUS 退出路径，`2` 为其他致命退出。阶段不到 2 时 `owner=0` 表示未知。阶段不到 3 时 `kr=-1` 表示未看到挂起返回，不是失败码。`kr=0` 表示挂起调用返回成功，不保证所有线程都停驻。其他值保留实际错误码，应先查挂起失败。

[解码器](../tools/boot-menu/cpu-core/halt/trace/decode.py)还要求原有的 PID 1 信号退出行和 panic 行。只在刚好一条 `F` 且与 `R` 的退出线程相同时给出 `one_same_tid`。再比较 `same_as_hold_thread` 可区分关机调用线程自身和另一条线程。同一线程也可能发生多个事件，输出不会自动认定因果关系。

| `F` 字段 | 意义 |
| --- | --- |
| `vm=-1` | 本路径没有直接调用 `vm_fault`，不能把 `code` 当成它的结果。间接对齐异常也可能触发嵌套故障。 |
| `vm=2` | `KERN_PROTECTION_FAILURE`，检查访问权限与操作类型。 |
| `vm=6` | `KERN_RESOURCE_SHORTAGE`，需要另查资源不足，不能直接归为 GPU 内存。 |
| `vm=9` | `KERN_MEMORY_FAILURE`，该地址所指的内存对象已销毁。 |
| `vm=10` | `KERN_MEMORY_ERROR`，内存对象未能返回数据，可能是暂时性失败。与信号 10 分属两个编号空间。 |
| `code`、`fsc`、`write` | 传给异常处理的第一个状态值、原 ARM 故障状态码、是否请求写权限。均不含故障地址。 |

状态定义来自配套 `osfmk/mach/kern_return.h`。直接调用返回 `KERN_SUCCESS` 或 `KERN_ABORTED` 时，原代码已返回。返回 `KERN_FAILURE` 时原路径可能在上报前 panic。这些情况缺少 `F` 不能解释成没有访问故障。若同时看到多个 `F`、进程退出线程不同或发生截断，保留不确定性，不用最后一行覆盖先前证据。

## 离线复现

基线源树 `297602cf` 的上一轮五项文件与当前主仓内容一致。依赖现有 `out/ports-20261212/kc/out/k27` 的三个源码文件、已生成头文件和对应 Clang 编译回执，另需 `out/rec-accept-1228/installer/kernel/kernel-k27.macho` 核对新增导入、LLVM 21、GNU patch、Python 3 和带 UBSan 的 C 编译器。

在 WSL 主仓根运行，输出目录须为新路径。

```bash
t=tools/boot-menu/cpu-core/halt/trace
o=out/rec-halt-next-1228
nice -n 15 python3 -B "$t/build.py" "$o/rebuild"
python3 -B tests/test_rec_halt_trace_objects.py "$o/rebuild"
nice -n 15 python3 -IB tests/test_rec_halt_trace.py -v
```

[构建脚本](../tools/boot-menu/cpu-core/halt/trace/build.py)只在临时投影应用补丁，对照原对象检查未损失已用导入。新引用限已有 `thread_tid` 和本补丁定义的阶段、报告符号。每个编译单元都有四个旧头目录不存在的警告，原 `sleh.c` 另有一个未用变量警告。没有用生成的对象替换上轮测试件。

- 本机 `out/rec-halt-next-1228/probe/` 中保留 `launchd.patch`、三个对象和 `record.json`。补丁 SHA-256 为 `2c1f6cc03f8f83ccce4805f054e470e60757b16d2275dc9e45e5d4bbfc1f07c8`。适配完整构建时，在上述版本的上游补丁都应用后、原始编译前，先对照 `project.py` 的三个 SHA-256，再在隔离投影用 `patch --fuzz=0 -p1` 应用一次。三个单元必须成套。
- [对象检查](../tests/test_rec_halt_trace_objects.py)检查实际调用重定位，确认挂起、两轮卸载、原异常分发和 panic 调用都保留。返回用户态函数完整 736 字节及重定位一致，局部字面量按实际内容核对。
- [合成回放](../tests/test_rec_halt_trace.py)将实际生成器的记录片段编入 [C 用例](../tests/test_rec_halt_trace.c)，替换外部调度、挂起和卸载调用。11 组检查通过，覆盖挂起失败、未返回、同线程、异线程、阶段变化、非直接故障、重复、截断及跨会话混入。证据在 `test.log`、`objects.json`、`build.log` 及 `SHA256SUMS`。

## 本机诊断配套

[配对入口](../tools/boot-menu/cpu-core/halt/trace/pair.py)只支持本机留存的构建环境。工作目录为主仓根。首个命令仅读取已联编件。最后一行供需要重新生成配套时使用，输出目录必须尚不存在。

```sh
d=tools/boot-menu/cpu-core/halt/trace
t=out/rec-halt-next-1228
python3 -IB "$d/pair.py" --check "$t/paired"
python3 -IB tests/test_rec_halt_trace_pair.py "$t/paired" -v
nice -n 18 python3 -B "$d/pair.py" "$t/next"
```

| 文件 | 本机 SHA-256 |
| --- | --- |
| `paired/kernel-k27.macho` | `3ca165c720859a621f290f4ec1fca48bd682688854c3a8facadeb663b38bddf6` |
| `paired/kc.bin` | `e596d7a02de427eb39fa652c65a3d74c25e21333e2310d4b2369101ceafe11b4` |

两件及 `pair.json` 的校验表在 `paired/SHA256SUMS`。新旧 K27 与 KC 交叉组合都会被拒绝。`check-final.log` 为独立增量回放，重新生成的两件和回执逐字节相同。`test-pair.log` 记录三组独立检查。上期仅对象阶段的文档快照 `trace-objects-doc.md` 对应旧 `SHA256SUMS` 的文档摘要。本期采用 `LINK-SHA256SUMS`。

### 还原旧环境

1. [内核生成器](../tools/boot-menu/cpu-core/halt/trace/kernel.py)读取 `out/ports-20261212/kc/out/k27` 保留的源码、1,092 个链接对象及编译记录，校验内存配置 `fki-loans-v1` 对应的 Git 树 `426ee59a`。原 12 月 27 日构建对象目录已清理。用原脚本在隔离目录把 23 份补丁补到 28 份。重编 7 个修改的 C 文件、引用 `pa_valid()` 内联检查的 `pmap_data.c` 以及带独立诊断标记的版本文件。未合入 AST 候选。
2. 还原对照核 `4d876ebc` 和旧 `f9d26eb3` 的 `__TEXT_EXEC,__text` 都有 10,321,116 字节，29,212 个符号名称与地址完全一致。归一两个构建目录前缀后字符串多重集合一致。逐指令差异只有 58,865 个 ADD 立即数、7,823 个 ADRP 立即数及 2,017 个指向 `__hib_text` 相同段内偏移的分支。构建路径、字符串顺序和版本标记仍有差异，未逐个证明地址对的指向及所有运行时语义。只在此重建核上将三个取证对象作为同一组替换。
3. [访客链接器](../tools/boot-menu/cpu-core/halt/trace/guest.py)从 `out/rec-accept-1228/installer/kernel`、`out/rec-airfix-1228/native/guest` 原 family 配套、`out/rec-join-1228/local-set/pen`、`out/kc-source-1r38lndr`、匹配的网络头和私有 `private/repro-1212/pair-clean/tools/kc-stock.unpack` 重放原先八驱动。先用原核得到完全相同的 `65cd6ba2`，再把同一批对象与取证核链接。保留原键盘、笔、电源、图形和无线候选，未升级其他模块。
4. 校验 83 项镜像的成员集合、97 项原预链接数据、八驱动架构和原生描述、FKI 分段及借页、Apple 原始度量、无线 471+684 槽和电源 273 槽。原四处第 16 槽 SDK 保留位差异仍可见，沿用原始目标和鉴别参数核对。驱动重定位地址随新核改变。KC 内核执行代码和字符串与独立取证核逐字节相同。挂起、两次卸载、直接缺页处理及异常上报调用仍在，返回用户态仍只检查一次 AST。上述检查不代表无线注册、关机或恢复已经通过。

`ld64` 的 `N_OSO` 调试记录含绝对路径和对象秒级修改时间。工具独占临时目录 `out/rec-halt-next-1228/attempt`，仅在九个新编译输出固定记录时间，完成后释放。保留的原对象、编译工具和 `probe` 三个对象及其原时间都是本机逐字节重放所需输入。改动旧时间戳、移动根目录、换对象或混搭旧包会使校验失败。本地流程尚不能从公开源码单独重放，诊断内核与 KC 不应上传或替换默认安装清单。

## 现场接口

先取得并核对真实链接、安装和加载的诊断 KC 身份。身份校验由配套流程负责，不能仅凭日志内的标签认定版本。若后续已授权且确有新的正常关机会话，用原有 FKI 内核日志保留同一次 `reboot: pid 1 launchd opt 0x8 error 0` 起至 `XNU panic:` 后或卸载返回的窗口。只把一次会话的窗口路径传给解码器。

```bash
python3 -IB tools/boot-menu/cpu-core/halt/trace/decode.py "$HALT_WINDOW"
```

退出 0 表示拿到同线程的单次关联或系统卸载已返回，退出 1 表示证据不足以唯一关联，退出 2 表示格式、阶段、启动边界或信号证据不完整。最终停机仍需沿用宿主停机及资源归还回执。脚本没有实际部署、触发关机或读写设备的功能。
