# 独立启动时补充分配内存

当前宿主内核源码已经合入本页的四项改动。[原生三仓配套](KERNEL.md)列出当前版本和核对命令。下文的旧机数据用于说明补充分配的原因。

## 实机为什么只见到约 8 GB

更换前，16 GB 机型的 A 槽 Boot 为 `4a478ef8`，内核 `958a83d6`。它已去掉旧 Boot `0b868ade` 的 `mem=8G` 和固定预留，运行时三个预留值为零。8 个 vCPU 都在运行。运行包 `1b570cd7` 的目标为 10496 MiB，主分配拿到 7616 MiB，分 17 段，有 1 个空洞。原有小块补充分配未拿到内存。macOS 读回 `hw.memsize=7985954816`，与 7616 MiB 相符。

原路径中的 `pfn_range_valid_contig` 在有引用的页上提前返回。空闲总量即使很大，也未必存在足够长的全空闲区间。旧样本没有记录每一页的所有者。见[启动时序](REC-MEMORY-WINDOW.md)及[小块尝试](REC-EXTENTS.md)。

## 本次改动

- 只有原分配已可用，且小块补充以 `low` 或 `oom2` 停止时，才进入新路径。原来的最小首段、地址跨度、空洞数、句柄数和宿主保护线继续生效。
- 内置 FKI 新增 `fki_contig_fill`，仅考虑同一区、在线、可迁移的普通页块。排除设备专用 CMA、保留页、脏页、锁定页等。允许 Linux 在隔离时尝试迁移符合条件的页。扫描只提供提示，成功取得范围后才清零和交给访客。
- 每次仅取 64 MiB，遇到忙区间每次调用最多尝试 8 个候选。申请前后检查扣除 CMA 的宿主余量。布局或余量不满足时归还新块，保留已有分配。复用 `fki_contig_free`。这是启动时补充，不支持运行中的内存热插拔。

| 对照 | 结果 |
| --- | --- |
| 原有导出接口 | 7346 项逐项相同，新增 `fki_contig_fill`，CRC `0x1769c2ff` |
| 旧模块配新内核 | 104 项导入均兼容，未启用新路径 |
| 新模块配旧内核 | 缺新增接口，离线检查拒绝 |
| 新内核及新模块 | 105 项导入匹配，80 项运行文件中仅模块及两处摘要变化 |
| 8、12、16 GB 合成场景 | 22 组分配及回收用例。16 GB 例子在有合适区间时补了 45 块，从 7616 到 10496 MiB。没有合适区间时仍为 7616 MiB |

合成用例复用了真实分配代码和访客布局检查，但用桩函数替代 Linux 迁移。实机能增加多少、迁移耗时以及对宿主的影响仍待验证。

## 离线复现

无需设备的用例可在 Linux 上运行，需要 C 编译器、ASan 和 UBSan。

```bash
python3 -IB tests/test_rec_fit.py -v
python3 -IB tests/test_rec_fit_read.py -v
```

在集成仓库根目录运行。将 `GKI` 指向[配套内核提交](KERNEL.md#独立启动源码对照)所在工作区的绝对路径，并设置原配套工具目录 `ACK_ROOT`。准备阶段直接导出含 FIT 的提交，输出原始 `fit.json`。回执中的基线提交记录了改动的来源。不要再次运行 `host.py` 或给导出树叠加补丁。

~~~sh
set -eu
export ACK="$PWD/out/native-fki/ack"
bash "$GKI/tools/prepare-build.sh" --check
bash "$GKI/tools/prepare-build.sh" fki "$ACK/src"
JOBS=8 bash tools/boot-menu/memory/fit/kernel.sh "$ACK"
(cd "$ACK" && sha256sum -c "$GKI/patches/rec-fit/kernel.sha256")
~~~

使用新目录，保留已有的已核验结果。构建外部模块和原生运行包时使用同一个 `ACK` 和配套的符号表，见[构建指南](REC-AI-GUIDE.md)。实际分配量和停机回收需要另行查看同次启动的设备记录。
