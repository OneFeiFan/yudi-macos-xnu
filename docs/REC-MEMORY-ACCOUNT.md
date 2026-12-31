# 独立启动前的内存去向

以下为旧版分段分配记录。当前内存配置见[开发基线](CURRENT.md#26b123-开发基线)。

**实机 1506 的目标和实得容量都是 7936 MiB。** 该会话没有记录分配前的文件缓存、匿名页和内核占用，无法把 5130.32 MiB 非空闲量归给某个服务，也不能保证它们都能释放。后续[八核会话](REC-CAPACITY.md)已取得全部六个阶段的记录，启动时调试页驻留从 228528 KiB 降至 0，访客实收仍与四核相同。

## 从现场记录能确定什么

设备运行 `kit-a7d8168289e3e3fb`。容量以 1024 KiB 为 1 MiB。原始记录保留在本地，公开说明仅使用汇总值。

| 1506 的指标 | 数值 | 解释 |
| --- | ---: | --- |
| Linux MemTotal | 15881200 KiB | 内核可管理总量，不等于标称容量 |
| FKI 预算读取的 MemFree | 10627752 KiB | 10378.66 MiB |
| 两者之差 | 5253448 KiB | 5130.32 MiB，含可回收及不可回收部分 |
| 宿主保护线 | 1984 MiB | 已有保护继续保留 |
| 实际分配 | 16 段，合计 7936 MiB | 访客读回 8321499136 字节，4 核 |
| 超出当时保护线的余量 | 458.66 MiB | 分配前 MemFree 减保护线和访客容量，非分配后实测 |

按该轮的 256 MiB 启动余量、256 MiB 对齐推算，目标达到 8192 MiB 需要至少 10432 MiB 的 MemFree，比记录多 54616 KiB，即 53.34 MiB。这个差值仅适用于当时的预算和同等负载，不能据此提高后续预算。[主预算](../tools/boot-menu/rec-memory.py)和分配器始终按新读数、当轮条件及保护线决策。

启动前的 [包装脚本](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/device-launch/bind-candidate.py) 运行 `sha256sum -c sha256.installed`。检查、确认和实际启动会多次读取同一批文件，同一文件页不能按读取次数重复计入。1506 的运行包 81 个普通文件总计 402088588 字节，约 383.46 MiB，其中 `lib/libxnu_m2v.so` 约 258.19 MiB，KC 约 85.70 MiB，传输盘只有 188416 字节。单看这批文件的逻辑长度，解释不了 5 GiB 差额。另有原生显示、无线、跟踪、宿主和系统常驻进程在采样前已运行。既有启动日志记录了时间顺序，缺少各阶段内存分项。

## 启动时怎样测量

可选的 [yudi-rec-mem](../tools/boot-menu/memory/account.c) 是一次性静态可执行文件。每次读一组 `/proc/meminfo` 和启动时钟，若已提供经过校验的配套根目录，再用 `mincore` 查询自有文件驻留量。不读取工作盘，不扫描应用内存，不输出路径、PID 或用户信息。日志字段缺失用 `-1`，分析时转为空值。`cost_ms` 只统计程序内部时间。

| 阶段 | 时机 | 记录 |
| --- | --- | --- |
| launch | 全量校验完成，持有启动锁，显示模块和宿主尚未启动 | `.memory.log` |
| wifi | 显示模块、无线准备之后，启动跟踪之前 | `.memory.log` |
| host | 采集启动后、准备执行访客启动探针。若设备支持提前启动宿主，已等待其就绪 | `.memory.log` |
| budget | 实际启动探针在预算读取前 | `.boot.log` |
| prepared | 准备传输盘等步骤之后，加载模块之前 | `.boot.log` |
| owned | 启动器报告就绪 | `.memory.log` |

`owned` 反映就绪附近的宿主状态。访客拿到的容量仍需对照 FKI 持有量和访客回读。原生显示与首次校验已经早于 `launch`，因此早期累积仍归入首份快照。工具另接受 `enter`、`verified`、`storage`、`native` 和 `returned` 单次观测，当前六点接入未自动触发这些阶段。

- `Cached` 包含部分共享内存，`Cached - Shmem` 仅作文件缓存估计。`AnonPages`、`Slab`、`KernelStack`、`PageTables`、`Percpu` 和 `Buffers` 用于观察大类变化。`residual_estimate_kib` 是非空闲量减去上述大类及 `Cached` 后的近似差，可能受计数重叠或刷新时差影响，不代表某一设备的专用内存。
- `Mapped`、`Active(file)`、`Inactive(file)`、`Dirty`、`Writeback`、`SReclaimable` 和 CMA 等计数与大类有重叠，不另行相加。`debug_kib` 是 `m2v_kib` 的一部分，二者及 `kc_kib` 均已可能计入系统文件缓存。
- `MemAvailable` 只作为背景信息。成功发出建议、驻留量下降、全局空闲量上升和 FKI 最终分配增加是四个独立判断。只把随后的正式 `FKI_BUDGET free_kb` 视作启动器的实际输入。

## 只建议回收调试页

接口为 `bin/yudi-rec-mem STAGE [RELEASE] [--release-tail]`。默认只观察。仅在持有启动锁、确认完整包摘要且未启动宿主时，由[启动接入](../tools/boot-menu/rec-memory.py)在 `launch` 调用一次并带最后一个参数。一次性由调用位置保证，无落盘计数。没有常驻进程，不全局清缓存，不修改预算，不在异常时重试。调用失败允许启动器继续原流程。

只允许本次已验证的 B13 渲染库，SHA-256 为 `26dfee96b281e8ff9886947b6cea00989584f51255e2e18048df793430db4793`。包生成端绑定整库摘要，启动器执行整包校验，助手再次匹配清单、文件长度、ELF 头、八个程序段和构建 ID，不额外顺序读完整库。根目录必须是规范的私有发布路径，助手必须来自该包。拒绝非普通文件、硬链接、符号链接、其他文件系统类型、可被组或其他用户写入的文件及已有访客模块的状态。仅对 ext4 或 F2FS 生效。

实际 ELF 程序段最末文件偏移为 27185888。六个连续、不参与装载的 `.debug_*` 节位于半开区间 `[27185986, 261203674)`。随后六字节填充，普通符号表始于 261203680。建议范围两端按实际页大小向内对齐，不触及填充、符号表、字符串表、运行代码、KC、工作盘或传输盘。仅在 `mincore` 确认存在驻留页时，以只读描述符调用一次 `posix_fadvise(..., POSIX_FADV_DONTNEED)`。该调用是文件缓存建议，内核可保留映射、忙碌或脏页。工具不执行文件写入、同步或截断。

| 页大小 | 完整调试页范围上限 |
| --- | ---: |
| 4 KiB | 228528 KiB |
| 16 KiB | 228512 KiB |
| 64 KiB | 228480 KiB |

`advice=off` 为只观察，`unpaired` 表示不满足受控条件，`unknown` 代表调试页驻留不可测，`cold` 代表没有驻留页，`error` 表示建议失败并附带 `rc`。`advised` 仅表示系统调用返回成功。分析结果中的 `observed_debug_drop_kib` 与 `concurrent_free_delta_kib` 分别为驻留变化与同时段全局变化，不保证相同。

## 复现与交接

在主仓根目录运行，构建目标必须为新目录。`QEMU_AARCH64` 指向已准备好的本地 `qemu-aarch64-static`。不提供模拟器或构建目录时，仅跳过 ARM64 产物回读项。

```sh
dest=out/rec-mem-account-new
bash tools/boot-menu/memory/build.sh "$dest"
REC_ACCOUNT_BUILD="$dest" REC_ACCOUNT_QEMU="$QEMU_AARCH64" \
    python3 -IB tests/test_rec_mem_account.py -v
```

[离线回放](../tests/test_rec_mem_account.py)使用自建稀疏夹具，只实际写入三处小片段。真实 `mincore` 和 `posix_fadvise` 在该夹具中将调试页从 4 KiB 降至 0，其余两处驻留总计 8 KiB，内容和修改时间不变。另覆盖不授权、活动访客、错误文件、程序段越界、建议失败、分项计数、双日志顺序和 ARM64 只读模式。模拟环境不代表平板的页缓存行为。

对同一会话、同一目录且文件名前缀相同的两份日志，使用以下命令。`--kit` 可选，仅用于对应的发行归档，解析器流式核对库的 ELF 和摘要，不解包落盘。历史只有一条 `FKI_BUDGET` 时可省略 `--boot` 并直接传入该日志，缺失的阶段留空。

```sh
python3 -IB tools/boot-menu/memory/analysis.py "$base.memory.log" \
    --boot "$base.boot.log" --kit "$kit"
```

本轮未操作设备。下次同一套件启动应保留 `.memory.log`、`.boot.log`、FKI 段分配结果与访客回读，分别核对建议前后的调试页、真正预算读取的空闲量、保护线和实际拿到的容量。在首次测量前不承诺增加内存或提高帧率。
