# 独立启动的访客内存

**历史分配方案。** 旧包按启动时的空闲量分配。当前使用[橙狐早期独占预留](../tools/boot-menu/memory/exclusive/README.md#独占构建的变更)。 12 月 28 日的四核桌面 `a7d81682` 实收 7936 MiB，申请差额为零。见[分项记录](REC-MEMORY-ACCOUNT.md)与[八核实测](REC-CAPACITY.md)。八核目标 9984 MiB，实收仍为 7936 MiB。下一步见[分配终止诊断](REC-ALLOC-END.md)。下表及 8448、8704 MiB 试算仅对应 12 月 27 日的较早样本。

## 从启动快照到访客回读

2026-12-27，同一台 16 GB yudi，Linux 报告内存 15881200 KiB，即 15508.98 MiB。下表单位为 MiB，按未取整数据计算。

| 项目 | kit-485ac240a0c2ff5d | kit-fc7d82eb21000b64 |
| --- | ---: | ---: |
| 分配前 Linux 非空闲量 | 4711.05 | 4735.26 |
| 分配前 MemFree | 10797.93 | 10773.73 |
| 宿主保护线 | 1984 | 1984 |
| 可分配上限 | 8813.93 | 8789.73 |
| 启动器参数 ram_mb | 8256 | 8256 |
| 含引导数据的分配目标 | 8320 | 8320 |
| 访客 hw.memsize | 8192 | 8192 |
| 宿主 FKI 分配记录 | 16 段，合计 8192 | 无段记录 |

- Linux 非空闲量按 MemTotal 减 MemFree 计算，可能包含缓存、内核和设备占用。现有记录不能把这部分都归给橙狐、无线服务或不可回收内存。标称 16 GiB 与 MemTotal 的差额约 875.02 MiB，不计入访客预算。
- [启动器](../tools/device-launch/fki-budget.sh)先留出总内存约八分之一，向上取整到 64 MiB，至少 1024 MiB。再扣除 512 MiB 最大引导尺寸，向下对齐到 64 MiB。两次最后这步分别损失 45.93 和 21.73 MiB。
- [装载器](../source/xnulinux/fki-memory/xnu-ko.patch)把实际引导尺寸加回请求。[离线工具](../tools/boot-menu/rec-memory.py)从两套归档各自读取 KC 顶层段和引导配置，算得相同的 94,846,976 字节，即 90.453125 MiB。这给最大引导预扣留下 421.55 MiB 未用。装载器再向下对齐，又少 26.45 MiB。由此得到 8320 MiB。引导数据已包括在内。
- [分配器](../source/xnulinux/xnu-ko/fki_extents.h)按 512、256、128、64 MiB 依次降档。首轮 16 段总量和跨度均为 8192 MiB，可确定每段 512 MiB。剩余 128 MiB 如果落在最低物理地址，需要容纳引导数据和至少跨度的 1/64，空间不足时会主动退掉。**这是可复现的解释，现有日志不能判定现场确因这一分支、页组不足或分配时余量变化而少了 128 MiB。** 第二轮只从访客读到 8192 MiB，没有沿用首轮段数。

## 候选和回退

工具默认只对账。加 `--propose` 才试算。保留 1984 MiB 保护线，另从初始余量扣除 `--margin-mib`，再向下取整到 256 MiB。用完整 512 MiB 段，最多附加一个 256 MiB 尾段。反算 `ram_mb` 时只扣引导字节中完整的 64 MiB 单元。额外余量必须是正的 64 MiB 倍数。无法增加容量、引导超过 256 MiB 或请求超过 15872 MiB 时沿用原请求。**额外余量只用于选目标，分配器强制检查的仍是原宿主保护线。**

| 最新样本 | ram_mb | 目标 | 比实机多 | 预计高于保护线 | 最后一段分配期间额外消耗 |
| --- | ---: | ---: | ---: | ---: | --- |
| 额外留 256 MiB | 8384 | 8448 | 256 | 341.73 | 341 MiB 可成，342 MiB 全部退回 |
| 额外留 64 MiB | 8640 | 8704 | 512 | 85.73 | 85 MiB 可成，86 MiB 全部退回 |

用真实 C 分配器、模拟物理地址和宿主空闲量。压力在最后一段请求前后出现，结果可能不同。

- 较早出现压力时，分配器能缩小下一段。首轮预算若到第 2 段已多用 110 MiB，8704 MiB 目标降到 8448 MiB。若到第 17 段分配中才发生相同变化，分配后低于保护线，整次分配返回 `-ENOMEM`，所有段释放。按变化后的空闲量另算可得 8448 MiB。未启用自动重试。
- 256 MiB 尾段在低地址且跨度过大时，实测分配器模型保留前 8192 MiB。只有 128 MiB 小段且引导区不足时会整体拒绝，不能保证任意碎片布局都能启动。
- 12 GiB 模拟输入为 8700 MiB 空闲、1536 MiB 保护。原结果 6656 MiB，新增尾段后可到 6912 MiB。地址分散或提早多用 253 MiB 时仍得 6656 MiB。8 GiB 模拟为 5700 MiB 空闲、1024 MiB 保护，原递减地址结果 4096 MiB，候选目标 4608 MiB，提前多用 69 MiB 时得到 4352 MiB。两种较小容量均未上机。
- 上机前需记录每段请求、失败码、是否退掉过低的尾段及分配前后最低 MemFree。启动成功后核对 FKI 持有量、访客容量和宿主余量，退出后核对全部归还。如未满足，保留原启动器，待会话完全退出后按最新空闲量走原流程。不要对活跃访客重复分配。

## 可选的独立启动包

给[独立启动联合装配](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md)中的完整 `prepare.py` 命令增加 `--rec-tune`。要求配对的 `--rec-guest`、`--rec-inputs`、B13 和 `fki-loans-v1`。请用新的输出目录，保留原启动包和选择记录。未指定时继续使用原预算与调度设置。

- 打包时从最终 KC 的内存段和实际配套文件计算引导尺寸。在宿主程序中检查协同调度支持。引导布局不符、镜像过大或缺少支持时拒绝生成。无需为这项配置重刷已经支持动态 FKI 的 `boot`。
- 启动时先记原始 `FKI_BUDGET`，再记 `FKI_REC`。后者的 `ram_mb` 是本轮请求。桌面按上节 256 MiB 余量选择，保留原保护线和最小值，安装及恢复模式沿用原预算。预检和实际启动分别读取 `MemFree`。打包、校验和解包形成的文件缓存会影响两次读数。启动脚本不会清空系统缓存。
- 仅指定 `--rec-tune` 时沿用 [4 个虚拟核](REC-CPU.md)，物理核为 4–7。橙狐启动宿主时选择 [B13 协同调度](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/GPU-B13.md#四核解码调度与偏移更新实验)。是否触发取决于宿主权限和工作负载。检查 `m2v_coop` 中 `raised` 与 `restored` 相等且非零、`errno=0`。未触发时不能推断性能收益。
- 平板上 `start.sh --check recovery` 只做预检。访客进入桌面后以 `sysctl hw.memsize hw.ncpu` 和同轮 FKI 分配回执验收。需要恢复时通过橙狐恢复上一启动项，或在该包保留的安装目录使用 `sh recovery.sh restore`，此时应已退出访客。

## 离线复现

在仓库根目录执行。不需要平板。下列测试不依赖私有套件。

```bash
python3 -B tests/test_fki_extents.py \
  FkiExtentsTest.test_rec_account FkiExtentsTest.test_recovery_margins \
  FkiExtentsTest.test_recovery_live_scan FkiExtentsTest.test_recovery_guest_receipt FkiExtentsTest.test_rec_tuned_budget -v
```

如有同一次启动的日志及对应的 B13 桌面套件，按需选择一种输入。分析工具仅读取归档，不解包到磁盘、不执行其中的脚本。套件与会话应由操作者按部署记录配对，工具不判断归档是否为当前设备的活动版本。

```bash
python3 -B tools/boot-menu/rec-memory.py actual-budget.log kit-485ac240a0c2ff5d.tar.gz
python3 -B tools/boot-menu/rec-memory.py live-scan.log kit-fc7d82eb21000b64.tar.gz \
  --budget-only --guest budget-actual.log --propose --margin-mib 256
```

第一种输入含单次 `FKI_BUDGET`、`xnu: FKI runs` 和 `xnu: FKI owned`。第二种只有同一轮的 `FKI_BUDGET`、`BOOT_INSMOD` 以及单独的访客 `_RAM_BYTES` 和 `_CPU` 回读。缺少宿主凭据时，`runs` 和 `owned_mib` 保持 `null`。多个会话混在一起、保护值不符或引导配置变化时应先分离记录并核对参数。工具适用于当前无初始内存盘、1280×800 直接帧缓冲的桌面配置。
