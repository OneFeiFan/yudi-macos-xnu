# 独立桌面的分段分配回读

[分配探针](../tools/boot-menu/memory/trace-alloc.patch)在每次进入分配循环的请求结束时打印一条 `YUDI_FKI_END1`。用[判读脚本](../tools/boot-menu/memory/end.py)核对同一场启动的目标、停止原因和访客可用容量。脚本只读取已保存的文件，输出数字与分类，不写设备或输出路径、地址、启动 ID。

## 输入和命令

在主仓根目录执行，`SESSION` 取完整的 `zero-diag-recovery-<boot_id>-<pid>`，`KIT` 是与本场桌面配套的 B13 runtime 归档。

```sh
python3 -B tools/boot-menu/memory/end.py "$SESSION.boot.log" "$KERNEL" "$KIT"
```

- 第一份文件来自启动探针，保留 `BOOT_START`、`FKI_BUDGET`、`FKI_REC`、八核时的 `FKI_REC_CPU` 和 `BOOT_INSMOD`。重命名后加 `--session "$SESSION"`。沿用旧式合并文件 `memory.log` 时，其中的 `runs/owned/span` 须连同时间戳逐行匹配当前内核日志，才可省略会话名。
- 第二份文件保留当前 `YUDI_STARTUP_CAPTURE_READY`、内核时间戳、`YUDI_FKI_END1`、`xnu: FKI runs/owned/span` 及可用的访客回读。**不要仅筛选 `fki:`**，探针直接调用 `pr_info`。内核文件可含旧场次，脚本只读取最后一个完整启动标记后的记录，核对本次开机 ID 和场次。重复标记、较新的另一场启动、错序、混用回执都不能通过。
- 从同一场访客控制台保留同一标签的两行读数，例如 `F8_RAM_BYTES` 对应 `sysctl -n hw.memsize`，`F8_CPU` 对应 `sysctl -n hw.ncpu`。只保留一对，命令回显不算读数。归档由 [rec-memory.py](../tools/boot-menu/rec-memory.py) 复算引导大小和核数，另需用原有配套验收核对实装模块摘要。相同预算或探针文本不能证明模块身份。

## 如何判读

| 输出 | 含义 |
| --- | --- |
| `paired`，退出 0 | 各档已接纳段数与字节、FKI 持有量、访客容量和核数吻合。`goal_minus_owned_mib` 仍可非零。 |
| `guest_unconfirmed`，退出 1 | 已有分配和 FKI 回执，缺访客回读，不能认定桌面容量。 |
| `allocation_failed`，退出 1 | 负返回码。`held_mib` 是回滚前瞬时量，`owned_mib` 为空。是否释放仍需[退出回执](REC-CPU-EXIT.md)。 |
| 退出 2 | 无本场探针、残缺或互相矛盾。保留原件，先找缺的字段，禁止借上一场补齐。 |

`s512/s256/s128/s64` 依次为尝试、成功、`-ENOMEM` 次数。降档后不会回升，每档最多一次内存失败。`low_boot`、`allocator`、`insert` 的末次尝试都未计为成功或内存失败。`min_guard_slack_kib` 是采样最低空闲量减保护线，不能代表每次失败时的可迁移连续页数。

- `goal` 达标，`run_limit` 达到 64 段。`reserve` 在请求前碰到宿主保护线，`below_unit` 表示余量不足 64 MiB。`oom64` 表示最小请求也收到 `-ENOMEM`，仍须区分底层分配原因。
- `guard_after` 表示接纳后低于保护线。`allocator`、`insert`、`layout` 分别定位到分配 API、入表、最终布局。失败回滚不等于已证实释放。
- `low_boot` 必须满足拟议跨度等于当前跨度加间隙和退回块，退回块严格小于引导字节加 `max(64 MiB, 拟议跨度 / 64)`。仅在间隙为零、拟议跨度不超过 16 GiB、退回块本身可容纳引导数据时，`prefix_only_upper_mib` 才报告假设将首段早期映射扩到紧邻段后，本次额外一块的理论上界。未证明映射可行、之后仍可分配或释放正常，`verified_gain_mib` 保留为空。

## 已核对范围

`python3 -B tests/test_rec_fki_end.py -v` 在临时目录编译投影过的真实 C 分配器，复用 [11 个合成场景](../tests/test_rec_fki_trace.py)，另检验跨场混入、损坏记录、临界值、访客缺失和容量不符。包括同样实收 7936 MiB 时，紧邻的 128 MiB 低块理论上界为 128 MiB，隔开 3072 MiB 的 256 MiB 低块收益上界为零。两者均为离线样本。

12 月 28 日原八核套件 `648afaff` 的既有记录目标 9984 MiB、实收 7936 MiB。旧模块未打印 `YUDI_FKI_END1`，工具已按缺证拒绝。该轮 2048 MiB 差额不能归给任何具体终止分支。

## 实机对照

2026 年 12 月 28 日，16 GB yudi，同一次 Linux 启动、同一工作盘、橙狐 `917d5ad6`、访客 KC `65cd6ba2`。短号仅标识本地试验。每次结束前一会话并确认返回后再切换。两次八核实验均在桌面回读 8321499136 字节，8 个执行线程分别在 0–7 核推进。显示采样为共享源，`host_uploads=0`。未做压力或性能验收。

| 配套 / 模块 | 对齐目标 | 大块实收 | 小块增加 | 结束条件 |
| --- | ---: | ---: | ---: | --- |
| `4f7b4bfc` / `0981d9a0` | 8960 MiB | 7936 MiB | 未启用 | `oom64`，最低空闲比保护线高 1472132 KiB |
| `fd25f84d` / `c03b3c03` | 8960 MiB | 7936 MiB | 0 MiB | `oom64` 后 `oom8`，第一阶段最低空闲比保护线高 1463240 KiB |

当前槽 `boot_a` 实读与零预留镜像 `4a478ef8` 相同。老镜像 `0b868ade` 的 `mem=8G` 没有出现在当前命令行。Linux 报告 `MemTotal=15881200 KiB`。FKI 的 `carve_mb`、`reserve_mb`、`mapped_carve_size` 均为零，无固定共享区设备。`carve_shm_mb=384` 是固定区域存在时的参数，当前未切出这片空间。结论仅限本次启动和当前槽。

两次均为 15 × 512 加 1 × 256 MiB，跨度与持有量相同。宿主保护线为 1984 MiB。已证实 64 MiB 连续申请收到 `-ENOMEM`。当前内核的 `alloc_contig_pages` 会先排除有页面被引用、保留或跨区的候选范围。空闲总量不能保证连片。额外四次申请中三次返回 `-ENOMEM`，一次拿到低于引导段的地址并退还。未观察到整组增长或运行期释放新段。后续首个宿主快照有 2418864 KiB 空闲，伙伴系统只有 28 个 4 MiB、80 个 2 MiB 块。该快照晚于分配，无法指认当时具体是哪一页占用，也不能推断设备上限。优先比较橙狐解密前后和加载前的连续页分布，再确定能否提早取得合适区间。勿据此降低保护线。

## 复现两种构建

沿用[相同依赖](REC-ALLOC-END.md#记录申请结束的原因)。`INSTALLER` 必须是原 `16f98f36` 安装器。先完成 `trace-alloc.py` 构建，再用以下命令分别生成两套输出。校验器仅接受本轮审核过的完整收据。外部内核、个人镜像和工作盘均不在公开源码里。

~~~sh
m=tools/boot-menu/memory
python3 -IB "$m/trace-kit.py" "$INSTALLER" out/fki-diagnostic out/fki-trace-kit
python3 -IB "$m/tail-build.py" "$MODULE_BUILD" "$KERNEL_OUT" "$INSTALLER" out/fki-tail
python3 -IB "$m/trace-kit.py" --tail "$INSTALLER" out/fki-tail out/fki-tail-kit
python3 -IB tests/test_rec_fki_tail.py -v
~~~

分别以新安装器执行[八核装配](REC-CAPACITY.md#构建选项)。使用同一恢复镜像做配对和增量模拟。`YUDI_REC_CHANGE=fki-end` 从八核基线切到诊断件，`YUDI_REC_CHANGE=fki-tail` 从诊断件切到小块件。每次复用 77 项，仅模块、入口、校验和两份配套信息有变化。选择前保存原选择与完整启动器摘要。失败时先核对[正常退出](REC-CPU-EXIT.md)，从该包的差量目录运行 `sh select-kit.sh restore "$LAUNCHER_SHA256"`，参数为当前待撤回包的完整摘要。核对前一选择和原工作盘，再从橙狐启动。

[小块投影](../tools/boot-menu/memory/tail.h)只在原布局有效、已达到下限且 64 MiB 返回内存不足时执行。维持首段、保护线、16 GiB 最大跨度和 64 段上限。32、16、8 MiB 只降不升。最多临时保留四个低地址块，避免分配器重复返回同一片。每凑齐 64 MiB 才核对新布局并接受，原有句柄保持不变。不足一组、布局失败或触线时仅归还未接纳的句柄和临时块。18 个离线场景覆盖足额、限段、跨洞、失败与归还，无法替代新增段的实机验收。

小块版本在原判读命令加 `--expect-tail`。`YUDI_FKI_END1` 只统计第一阶段。`YUDI_FKI_TAIL1` 另记接纳段数、低地址和回滚段数。判读器将两阶段之和与 FKI 实收及访客读数分别核对。`tail.added_mib` 只表示本场额外接纳量。旧 `rec-memory.py` 单独判读时假设最小段 64 MiB，不能用于确认新增小段。
