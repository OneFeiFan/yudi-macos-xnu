# REC 内存布局实验

**仍用 [EXTENTS1](REC-EXTENTS.md) 作实机对照。** 本实验只生成隔离头文件和离线验证结果，不构建安装包。上一版 `fd25f84d` 到 `oom8` 时没有增加容量。下文的 64 MiB 是一次尝试的上限，尚无实机收益证据。

## 原分配器的限制

以配套的 Linux 5.10.272 为准，路径相对内核 `common/`。现有 [内存采样](REC-MEMORY-WINDOW.md) 来自 16 GB 机型。

| 约束 | 依据及影响 |
| --- | --- |
| 默认 CMA | `drivers/fki/fki_main.c:94–112,562–650` 只在申请至少 64 MiB 时尝试默认 CMA。该机默认区只有 32 MiB，其余设备专用区域不能借给访客。没有启用固定预留的这台设备，缩小到 4 或 2 MiB 后直接走普通区域。 |
| 普通区域 | `mm/page_alloc.c:9028–9118` 的 `alloc_contig_pages` 从每个区的对齐起点搜索。整段先排除有引用、跨区、离线、保留和 Huge 页，再释放区锁尝试隔离。它没有传入目标地址的参数，失败后重复调用也不保证拿到新区间。 |
| 2 MiB 仍可能失败 | `PAGE_SHIFT=12`、`MAX_ORDER=11`。`include/linux/pageblock-flags.h:46–52` 与 `mm/page_alloc.c:8738–8748,8921` 令外层隔离覆盖 4 MiB。`mm/page_isolation.c:18–65,183–218` 会对整块调用 `has_unmovable_pages`。即使所求 2 MiB 空闲，另半块不可移动也可能阻止隔离。仅凭 `oom2` 无法判定确实遇到了这种情况。 |
| 物理地址 | `CONFIG_TRIM_UNUSED_KSYMS=y`。本机 `Module.symvers` 不含 `alloc_contig_range`，不能要求内核指定 PFN。候选只能在已合法持有的真实地址之间择优，不修改内核分配策略。 |
| 63 个洞 | K27 v1 访客排除表最多 63 项。两个实地址相邻的块可共用一段访客可用区，原宿主句柄仍分别归还。不能把真实缺口报成可用内存，不能改变首块或跨 16 GiB 窗口。 |

## 单次候选

[生成器](../tools/boot-menu/memory/layout/project.py) 锁定 `74782dd2` 的 EXTENTS1 头。仅在启动串行分配已退回失败组、终止原因为 `oom2` 或 `holes` 且目标还差至少 64 MiB 时，尝试追加一组。运行中的访客与 GPU 不做重排。

1. [页分配](../tools/boot-menu/memory/layout/exact.h) 复用 `alloc_pages_exact` 和 `free_pages_exact`，见 `mm/page_alloc.c:5451–5538`。从普通伙伴系统请求 4 MiB，首次失败后只用 2 MiB。没有指定 PFN、变更设备树或使用专用 CMA。请求标志只含清零、清标签、静默失败和禁用紧急储备，没有直接回收、唤醒 kswapd 或 `ALLOC_CMA` 条件，见 `mm/page_alloc.c:2448–2456,3631–3636,3960–3972`。普通区仍可能退到 DMA32，或消耗其他驱动日后会用到的高阶页，原总空闲保护线不能保证每个区都充裕。
2. 最多 42 次调用、40 个真句柄、同时持有最多 80 MiB 新页。每次检查剩余空间，获取后和提交前再检查保护线。使用真实返回 VA 和原分配长度释放，独立静态表核对所有权，已有 FKI 句柄沿用原释放路径。校验错误拒绝错放，`YUDI_FKI_LAYOUT1_OWNER_MISMATCH` 表示不能确认释放完成。
3. [选择器](../tools/boot-menu/memory/layout/choose.h) 在按 PA 排序的候选中恰取 64 MiB。动态规划只保留已选容量及上一块是否入选，优先最少新增空洞，再按每 2 MiB 到原区间的总距离排序。新增孤岛计一，两侧每接上一个区间减一。单次距离开销不超过 `32 × 8192`，小于一洞权重 `2²⁰`。复用原试算表和 `yudi_ram_finish` 校验后才提交。失败退回全部新页，成功仅保留所选。优化指标是访客可见洞数，未证明宿主长期碎片下降。

## 复现与结果

主仓 Linux 环境需要 Python 3、patch、支持 ASan 和 UBSan 的 C 编译器。单元测试只使用合成分配与设备树，复用 `tests/test_rec_extents.py` 和 `tests/test_fki_extents.py` 的 K27 解析及 pmap 谓词。

```bash
python3 -IB tests/test_rec_layout.py -v
python3 -IB tests/test_rec_layout_exact.py -v
# 以下可选。输出位置须不存在，父目录事先创建
python3 -IB tools/boot-menu/memory/layout/project.py out/layout-review
python3 -IB tools/boot-menu/memory/layout/check.py \
  out/android-fki-7hookp83/build-out/common out/rec-wifi-address/modules out/layout-abi
```

最后一项需复用 [EXTENTS1 说明](REC-EXTENTS.md) 中的内核构建目录和待投影模块源码，含对应的 `source` 链接、生成头、`Module.symvers`、唯一一份 `build.*/xnulinux/xnu-ko/xnu_main.c`，以及 `/usr/lib/llvm-14/bin`。Clang 虚拟头文件映射只影响这次编译，不写入既有输入。

| 本地证据，位于 `out/rec-layout-1228/` | 已验证 |
| --- | --- |
| `choose.log` | 60 组混排、13,020 个可行组合与穷举最优值一致。一个已有 63 洞的反例中，按申请顺序取前 64 MiB 不可用，挑选邻接块后剩 62 洞。 |
| `exact.log` | 12 个连续案例涵盖 4 MiB、2 MiB、混排、越界、重叠、低地址、粒度不符、容量不足、三处保护线、已达目标及重复关闭。96 个原句柄按原路径归还，无模拟页残留。 |
| `holes.log` | 模拟第 64 洞导致拒绝，退回该组 32 个待定句柄后再选择。已接纳 4160 MiB、32 洞变为 4224 MiB、0 洞，72 个句柄分别释放。两类回放通过 ASan 和 UBSan。 |
| `abi/check.json` | 候选头 `f2e841ba`。真实 `xnu_main.c` 与上述 Linux 头的 ARM64 C 对象对照，最大单函数栈帧均为 1008 B，尾段从 400 到 464 B。仅增加两个导入，配套导出 `alloc_pages_exact 0x5fc72f0e`、`free_pages_exact 0xeb44339a`。中间对象和临时源码已自动释放。 |

## 下一步判断

先看同一场次的 `END1`、`EXTENTS1`、实际拥有量、访客容量和启动耗时。若已达目标、保护线触发或首地址/跨度不允许，保留原版。若 `oom2` 或 `holes`，再看尽量接近分配终点的分区、迁移类型和 order 9/10 空闲块。`buddyinfo` 汇总含 CMA 等不适用页，`2 × order9数量 + 4 × order10数量` 只能估计采样时刻全区现成高阶块的 MiB 上界。缺少普通区份额、页块位置和并发变化，不能从汇总判定能取足一组。已有三次早期 [启动采样](../tools/boot-menu/memory/window/project.py) 只能定位变化窗口。

**未通过旧版 104 项 ABI 等价条件。** 当前仅对比独立 C 对象，未执行完整 Kbuild、LTO、CFI、模块装入、共享页借还或设备验收。保留原安装校验器。进入后续候选前还需单独核对新增导入的模块配套，令只读验收能严格配对前两条回执和 `YUDI_FKI_LAYOUT1`，并核对最终拥有量、宿主余量、启动耗时及正常退出后全额归还。现有 EXTENTS1 读者不适用于本实验。旧会话未安全退出时不做在线切换。
