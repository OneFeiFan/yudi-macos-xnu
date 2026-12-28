# FKI 小块分配与访客空洞上限

实机已通过橙狐 `917d5ad6` 加载 `1b570cd7` 进入桌面。新增 0 MiB，原因见[实机结果](#实机结果)。下文的合成用例仅检验分配器，不能用来预测容量。

## 边界

| 消费方 | 必须保留的条件 |
| --- | --- |
| [启动映射](../source/xnulinux/fki-memory/xnu-ko.patch) | 首段地址不动。最低一段必须独立容纳镜像、引导数据与 `max(64 MiB, 跨度 / 64)`，且落进启动窗口。物理跨度不超过 16 GiB。 |
| [宿主分配器](../source/xnulinux/xnu-ko/fki_extents.h) | 每个分配保留完整 `va/pa/size/handle`，按真实 PA 排序。即使两个分配首尾相连，也不允许一次宿主 VA 查找跨过它们，归还时逐个交回原句柄。扫描输出与借页按对齐的 16 KiB 组逐个验归属。 |
| [K27 v1](../source/xnulinux/fki-memory/0001-linux64-exclude-unowned-ranges.patch) 与 [pmap](../source/xnulinux/fki-memory/0002-linux64-host-pages-in-holes.patch) | 访客只看首地址、跨度、实际拥有量及排除表。相邻块之间没有洞。每个真正的间隙都须列出，首尾 2 MiB 对齐，最多 63 个有序非空间隙。超过时不能略过洞或向内取整，否则会把宿主内存交给访客。 |

[投影](../tools/boot-menu/memory/extents/project.py)锁定既有诊断与尾段组合头 `8fb25196`，再应用 [handles.patch](../tools/boot-menu/memory/extents/handles.patch)。保留大块主循环 64 段和原保护线，扩展仅沿用其 `oom64` 分支。32、16、8 MiB 之后再允许 4、2 MiB。每组凑满 64 MiB、按真实地址验完整布局后再提交。试算表只是引用。失败只释放该组和暂留的低地址块，已接纳部分保持原布局。

查找总数限制 1033，覆盖 1024 片外加低地址暂留与降档。预判剩余次数不足一组则停止。静态主表与试算表各容纳 64+1033 个句柄，只复制有效记录。以 8 个原始句柄、32 组各 32 片且无洞为例，双向合计复制 1,064,960 字节的句柄数据，不含排序、扫描、元数据或 Linux 分配开销。真正启动耗时仍需观测，尤其是每次 `alloc_contig_pages` 从低地址重新搜索与迁移。低于首地址的可用块仍可能全部被拒。

## 复现

```sh
python3 -B tests/test_rec_extents.py -v
# 如需独立审阅投影，最后一个参数须是不存在的新目录
python3 -B tools/boot-menu/memory/extents/project.py out/review-fki-extents
```

测试复用 `tests/test_fki_extents.py` 从两份访客补丁提取的真实排除解析和 pmap 谓词，逐 16 KiB 对照宿主查询，并检查每个 4 KiB 子页。用模拟 FKI 分配和设备树，不发起设备 I/O。ASan 与 UBSan 下 12 个场景通过，覆盖半组、低地址、越界、对齐、重叠、保护线、次数上限与释放。

| 合成输入 | 结果 |
| --- | --- |
| 1024 个乱序但紧邻的 2 MiB 块 | 连同初始 8 段共 1032 个句柄，0 洞 |
| 512 个分群的 4 MiB 块 | 共 520 个句柄，32 洞 |
| 每个 2 MiB 块前隔 2 MiB | 第二组导致 64 洞，回退该组 32 块，保留第一组 |
| 恰好 63 洞，下一组继续引入间隙 | 保留 72 个句柄和 63 洞，整组回退 |

安装有 `aarch64-linux-gnu-gcc` 时，另用项目 `fki.h` 和投影编译独立对象。本轮 `-O2 -ffreestanding -fstack-usage` 的入口栈帧 448 字节，BSS 73,424 字节。此数值不含真实内核调用栈、模块编译选项与宿主内核自身。临时头、对象和可执行程序随测试释放。候选摘要 `74782dd2`，离线记录 `out/rec-extents-1228/checked.log`。

## 配对构建及验收

在仓库根目录复用[终止诊断](REC-ALLOC-READBACK.md)的模块工程、配套内核输出和原始安装器。输出必须是新目录。用于派生安装器的基准模块为 `16f98f36`，生成器会重建并核对 `c03b3c03`，再对同一来源投影新头。下列命令不操作设备。

```bash
set -eu
umask 077
M=tools/boot-menu/memory
T=$(mktemp -d out/rec-ext-check.XXXXXXXX)
export TMPDIR="$PWD/$T"
base=out/rec-capacity-1228/paired/installer
python3 -IB "$M/extents/build.py" out/rec-wifi-address/modules \
  out/android-fki-7hookp83/build-out/common "$base" "$T/driver"
python3 -IB "$M/trace-kit.py" --extents "$base" "$T/driver" "$T/installer"
python3 -IB tests/test_rec_extents_read.py -v
```

真实 arm64 模块摘要 `7a95182f`，构建回执 `4c8641c9`。与上一版的 104 个符号版本、导入、依赖、参数类型及内核版本标识一致。用[启动采样说明](REC-MEMORY-WINDOW.md#配套)中的 `prepare` 函数，在原橙狐 `917d5ad6` 下配得 `kit-1b570cd7e1852319.tar.gz`。从 `fd25f84d` 到这套包的离线增量验证复用了 77 个运行文件，增量 259378 字节。拒绝过时确认、混配和运行中切换。实机已校验增量和实际加载的模块。中断续做与恢复旧包仅在模拟目录通过。

只在访客完全退出、驱动卸载、旧包和恢复入口可用后切换。保留默认安装选项。首次只换运行包，沿用旧橙狐与 `65cd6ba2` 访客 KC。保存启动和同一窗口的内核记录，按原名配对。下列 `KIT` 指向本次实际加载的 tar.gz，不能用同目录其他候选替代。

```bash
python3 -IB tools/boot-menu/memory/extents/read.py "$SESSION_BOOT_LOG" "$KERNEL_LOG" "$KIT"
```

要求读到同一次启动的 `YUDI_FKI_END1` 与 `YUDI_FKI_EXTENTS1`，核心数、访客容量、最终拥有量、组数和空洞数对得上。旧 `TAIL1` 不可混入。记录启动耗时和分配阶段时长，比较同一预算下的实际容量与退出归还。调用数增加可能拖慢启动，不能用模拟增益替代实测。失败时停用本候选，完全退出后恢复 `fd25f84d`。超过 63 洞需同步升级访客排除协议，当前直接拒绝。

## 实机结果

16 GB yudi，A 槽 `boot` 为 `4a478ef8`，沿用访客 KC `65cd6ba2`。保留旧包 `fd25f84d`。改动仅涉及运行包的 `REC-INPUT.json`、`boot-probe.sh` 和 `modules/xnu.ko`。从同次启动的两份日志与运行包回放得到以下结果。

| 观测点 | 结果 |
| --- | --- |
| 内存预算 | 启动器 10432 MiB，计入启动分配后目标 10496 MiB，最低空闲 5389968 KiB，高于保护线 2031616 KiB |
| 主分配 | 14 × 512 + 256 + 128 + 64 = 7616 MiB。再取 64 MiB 失败，`END1 stop=oom64` |
| 补充 | 14 ms，11 次请求中 4 次失败，4 个低地址块暂留，最后 3 块未成组，其中 1 个再遇低地址，`EXTENTS1 stop=low`。均未接纳 |
| 访客与桌面 | 跨度 7680 MiB，17 段、1 个洞。访客 `hw.memsize=7985954816` 与拥有量相同。8 核逐个有运行时间增量，Finder、Dock 和共享翻转有输出，桌面样本 `host_uploads=0` |

前次目标 8960 MiB、实收 7936 MiB。本次差额 2880 MiB，主分配在进入补充逻辑前已经少 320 MiB。两次宿主驻留和预算不同，不能把两次差值算成改动收益或损失。当前限制先于 63 洞上限和保护线触发。启动附近非 CMA 的 2/4 MiB 伙伴空闲块合计 60 MiB，不能推断可迁移后的上限。

### 只读页标记采样

```sh
aarch64-linux-gnu-gcc -std=c11 -Wall -Wextra -Werror -Os -static -s \
  tools/boot-menu/memory/block-census.c -o out/block-census
python3 -IB tests/test_rec_block_census.py
```

在有权限的 REC 上校验二进制后运行 `timeout 16 nice -n 15 ./block-census`。前后保存 `/proc/buddyinfo` 和 `/proc/meminfo`。仅顺序读取 `/proc/kpageflags`，输出聚合计数，不读内存内容，不改回收行为。仅适用本机 Linux 5.10 的 4 KiB 页及标志 32、33。物理地址有空洞，16 GB 机型的最高系统内存地址落在第 46 GiB，扫描边界 64 GiB。遇短记录或越界返回非零，不发表半份统计。

桌面运行约 13 分钟后采样用时 409 ms，宿主 MemAvailable 5018716 KiB、MemFree 114384 KiB。28608 个伙伴空闲页合计 114432 KiB，比采样前 MemFree 多 48 KiB，两种读数没有原子快照，2 MiB 至 512 MiB 各档完整对齐空闲块均为 0。2 MiB 档另有 326 块只含空闲页和带干净文件 LRU 标志的页。优先级按受限标志、其他、匿名或交换、脏文件、干净文件、全空闲分类，混有缺页的块单列。各档重叠，不得相加。干净文件页可能有引用，other 包括无法判类和已分给访客的页。这是运行中采样，无法反推出启动瞬间的阻断页。后续优先比较[早期内存窗口](REC-MEMORY-WINDOW.md)，不强制全局回收。

没有验证本包正常关机、长稳或组合负载。上一包在关机时的[故障](REC-HALT.md)发生于切换之前，按[人工恢复记录](REC-HOST-RELEASE.md)处理。
