# 低地址块与启动首段

**保留现有启动首段。** 当前证据不支持把最早找到的小块直接放到访客物理内存开头。本实验只保留已经握在手中的合规高地址片段，额外记录被退回低块的连续性。仅在主仓离线投影，未装入平板。

## 本轮实际限制

主会话实机记录 `10075.515552` 的 `END1` 和 `10075.529552` 的 `EXTENTS1` 相邻。主分配成功 14 × 512、256、128、64 MiB，共 17 段、7616 MiB。跨度 7680 MiB，只有一个 64 MiB 的洞。目标 10496 MiB，相差 2880 MiB。主分配最低空闲 5,389,968 KiB，高于 2,031,616 KiB 保护线。下述计数来自这次启动，不混用同一份启动日志中的旧场次。

- [尾段分配](../tools/boot-menu/memory/tail.h) 与 [EXTENTS1 补丁](../tools/boot-menu/memory/extents/handles.patch) 在第 **五** 个低地址返回时停止。故 `calls=11 oom=4 low=4 partial=3` 表示 7 次成功，4 个暂存低块，第 5 个低块已计入 `partial`，另有两个不低于首地址的暂存块。未提交任何完整组。
- 四次降档后第五个低块为 2 MiB。另四个各不超过 32 MiB，故低块总量按计数可为 10 至 130 MiB。两个高地址块均来自 `32/16/8/4/2`，未凑成 64 MiB，合计最少 4、最多 48 MiB。这个范围只由计数推导，不能断言高块能通过跨度、早期映射或余量复核。
- 约 `10075.74` 的 `pagetypeinfo` 显示，Normal 区 Movable 的 order 9/10 为 25/2，Unmovable 另有一个 order 9，Reclaimable 两档都是 0。按 4 KiB 页计算，合计 `26 × 2 + 2 × 4 = 60 MiB`。CMA 两档 46/43 不计入。采样晚于退还，不能把 60 MiB 再加上暂存块，也无法反推真实地址。这次既未触发 [LAYOUT1](REC-LAYOUT.md) 的进入条件，采样时非 CMA 的合计也不足一组。

## 为什么不改选首段

[宿主原分配器](../source/xnulinux/xnu-ko/fki_extents.h) 逐次按真实 PA 排序。只要下方返回了能容纳启动数据和早期保留量的独立大块，主循环本就可以让它排到最前。改变句柄顺序、先申请小块或指定别的虚拟地址不会增加物理连续空间。

1. [启动代码](../source/xnulinux/fki-memory/xnu-ko.patch) 对应配套 `xnu_main.c` 的 `run_m2b`。主机先定出 `img.region = guest_ram.runs[0]`，在一个 L1 槽内按 2 MiB 物理块建立 L2 映射。映射长度同时受首个句柄的大小及该槽剩余范围限制。启动参数、设备树、帧缓冲和序号页都在前部。宿主端仍按该句柄的 VA 加偏移读取帧及控制信息。
2. [K27 对应改动](../source/xnulinux/fki-memory/0001-linux64-exclude-unowned-ranges.patch) 的 `arm_vm_excluded_init` 要求首个缺口在 `topOfKernelData + max(64 MiB, span/64)` 之后。当前启动估算 94,846,976 字节，跨度 7680 MiB，宿主要求至少 210.453125 MiB，按 2 MiB 对齐至少 212 MiB，按原单句柄档位至少 256 MiB。扩大跨度只会维持或提高门槛。只有 130 MiB 的低块即使彼此紧邻，也不能独立承担首段。
3. 唯一值得跟进的低块是从下方无洞接上原首段的真实 PA 前缀。即使某次出现这种连接，也要先让启动映射覆盖多句柄前缀，保证帧缓冲与控制数据逐段合法定位，避免从首块 VA 越界，并保留每个真实句柄单独释放。当前日志没有距离与连续性数据。本实验不接纳该前缀，不重写映射。
4. [K27](../source/xnulinux/fki-memory/0001-linux64-exclude-unowned-ranges.patch) 用 `memSizeActual` 和物理跨度差检验洞表，`max_mem` 与 `max_mem_actual` 均扣除洞。按 64 MiB 凑组来自宿主策略和旧版读者。末组单独保留已通过校验的 2 MiB 对齐块不要求变更 K27 洞表协议。

## 可接纳的增量

[投影](../tools/boot-menu/memory/anchor/project.py) 锁定原 `74782dd2` 头。只有 `stop=low` 才在 `EXTENTS1` 基线回执后执行 [retain.h](../tools/boot-menu/memory/anchor/retain.h)。从最后有效布局重新试排不低于首段的暂存块，要求未超过原目标、16 GiB、63 洞、首个句柄容量、实际 L1 剩余映射及宿主保护线。合格时一次接纳，不合格则整批原样退还。五个低块始终逐个归还，不增加物理分配调用，不改变 Android 分配策略、GPU 持有页、宿主启动流程和已发布区域。

新增 `YUDI_FKI_ANCHOR1` 只输出大小与计数。`span_mib` 指复核前跨度，`first_mib` 为原首个句柄大小，`low_mib` 为五块总量，`largest_mib` 为其中最长连续段，`touch_mib` 为贴住原首段的长度。`ready_mib` 和 `n32…n2` 是原待定高块，`kept` 是实际新增句柄数。随后 `FKI runs/owned/span` 才是最终宿主值。[专用读者](../tools/boot-menu/memory/anchor/read.py) 保留原回执、预算、上下限、CPU、启动顺序及逐字节验收，允许经过核对的末组按 2 MiB 结算。未附访客回执只返回 `guest_unconfirmed`。原读者继续拒绝新增的非整组结果。

## 离线复现

```bash
python3 -IB tests/test_rec_anchor.py -v
# 单独查看候选头，可选。输出路径须尚不存在
python3 -IB tools/boot-menu/memory/anchor/project.py out/anchor-review
# 复用匹配的 Linux 5.10.272 构建输出和待投影的原 Wi-Fi 模块源码
python3 -IB tools/boot-menu/memory/anchor/check.py \
  out/android-fki-7hookp83/build-out/common out/rec-wifi-address/modules out/anchor-review-abi
# 仅限以后取得本实验实际配套与同一场回执时
python3 -IB tools/boot-menu/memory/anchor/read.py "$SESSION_BOOT_LOG" "$KERNEL_LOG" "$MATCHING_KIT"
```

- `out/rec-anchor-1228/test.log` 对应候选头 `91405a2d`。复用真实 K27 洞表与 pmap 条件，以合成地址和分配结果通过 ASan、UBSan 下 9 个场景及 15 个回执反例。相同尾段计数可以接纳 4 或 48 MiB，也可能因跨度、L1 边界或保护线拒绝。低块分别模拟不相邻、相邻 10 和相邻 130 MiB，保留首地址，退出各原始句柄只还一次。没有额外分配重试。
- `out/rec-anchor-1228/abi/check.json` 锁定 `xnu_main.c`、配置、`Module.symvers` 和 `.xnu_main.o.cmd` 归一化摘要。LLVM 14 重放原 AArch64 Kbuild 单元参数，保留 CFI 与 ThinLTO，虚拟文件覆盖只应用于临时候选头。两份位码均有相同的 114 条未解析符号记录。这个计数属于翻译单元，不能替代最终 `xnu.ko` 的 104 项符号版本、依赖和参数比对。临时头、位码与拆分 IR 已清理。

实机增益仍未知。即使保留 48 MiB，仍差 2832 MiB。若后续有 `touch_mib>0` 再评估启动前缀，若为 0 则保留原首段。更大缺口需要比较启动早期普通区的高阶页、固定占用和启动时机。未完成模块链接、安装配对、实机启动与退出验收之前，继续沿用已验证配套。
