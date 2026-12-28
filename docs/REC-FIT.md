# 独立启动时补充分配内存

本页记录最初的离线构建和配对。随后在 16 GB 测试机上使用了 Boot `691f9d17`，见[独立桌面实测](REC-JOINT-DAY.md)。[实机源码和原构建工具](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1)已经归档。此处的合成内存用例不代表实机可达到同一分配量。常规安装见[内核说明](KERNEL.md)。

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

完整配套依赖本地私有输入。先按[小块配套](REC-EXTENTS.md#配对构建及验收)和[内存时序配套](REC-MEMORY-WINDOW.md#配套)准备同一版对照。下面使用已验证的目录，复制后需按实际路径设置 `C`、`N`、`S`。需要原机两种启动镜像、匹配的 REC 与固件、模块构建树、ACK 工具链、bubblewrap、kmod 以及 LLVM。只使用[独立内核仓库](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max)导出的固定版本，准备脚本摘要 `55b5882502cbcc3ab05581412193da4df2cd7b2e0b5a39f1e321a7ccea5cf2cd`。所有改动投影到本项目的 `out/`，不修改该仓库。

```bash
set -euo pipefail
umask 077
GKI=../yudi-gki/kernel-dev
# 使用上方实机分支，保留 Git 历史。准备工具随该提交提供，导出对象仍是下方指定的原始 FKI 基线。
git -C "$GKI" cat-file -e 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d^{commit}
printf '%s  %s\n' 55b5882502cbcc3ab05581412193da4df2cd7b2e0b5a39f1e321a7ccea5cf2cd "$GKI/tools/prepare-build.sh" | sha256sum -c -
unset YUDI_FROM_PATCHES YUDI_FIXES
F=tools/boot-menu/memory/fit
W=out/rec-memory-fit-local
C=out/rec-fki-timing-1228
D=out/dual-boot/device-20261212
test ! -e "$W"
mkdir -p "$W/ack" "$W/tmp"
export TMPDIR="$PWD/$W/tmp"
export ACK_ROOT=$(realpath "$GKI/../kernel-sources/ack-5.10")
bash "$GKI/tools/prepare-build.sh" fki "$PWD/$W/ack/src" 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d
python3 -IB "$F/host.py" "$W/ack/src" >"$W/ack/fit.json"
JOBS=8 bash "$F/kernel.sh" "$W/ack"
python3 -IB "$F/module.py" out/rec-wifi-address/modules "$W/ack" \
  "$C/paired/installer/modules/Module.symvers" "$C/driver/xnu-diagnostic.ko" "$W/driver"
python3 -IB "$F/installer.py" "$C/paired/installer" "$W/ack" "$W/driver" "$W/installer"
# 使用 REC-MEMORY-WINDOW.md 的 N、S 和 prepare 函数定义
prepare "$W" "$N/image" "$N/projection"
python3 -IB "$F/pair.py" "$D/android.img" "$C/paired" "$W"
python3 -IB tests/test_rec_fit_pair.py "$D" "$C/paired" "$W"
```

输出为 `pair/boot.img` 和 `pair/pair.json`，运行包在 `prepared/`。配对器锁定原机 Boot v4 的确切哈希、空预留参数和 ramdisk，只接受签名预留区及尾部全零的已知原件。它只替换内核字节及长度，回读检查。不提供签名或刷机功能。生成路径、工具链或其他输入导致哈希不同时应核实差异。尚未验证跨机器逐字节复现。

| 文件 | 此次 SHA-256 |
| --- | --- |
| Boot | `691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2` |
| Image | `89829edda3db334ec2743d43a00a47129a832955cbc117dc5ae0b2606801f145` |
| xnu.ko | `dcc64878e61efb98d398ac81e94c65677949c6c2fac6a1eb11fb54626d4c48b0` |
| kit-e2210effed4d6906.tar.gz | `0f2a21002ea86528cd9c254291bfbe56fefee226add83541f4282976ef3d6fc3` |

下一步请用[带启动检查的安装器](REC-FIT-START.md)从上述材料生成 `69a5f3e2` 运行包。不要直接选择未经此检查的 `e2210eff`。

## 下次实机验证

设备端常规预检尚不核实新 Boot。必须先核准当前槽镜像、运行内核和模块，确认可恢复，不能只凭版本号或 REC 的配套检查选用新模块。保持橙狐 `917d5ad6`、访客 KC `65cd6ba2` 不变，单独验证内存。保留对照 Boot `4a478ef8`、旧模块 `7a95182f` 和运行包 `1b570cd7`，恢复时成组切回。另行处理旧访客关机故障，不强行卸载。

保存同一次启动日志。用 `python3 -IB tools/boot-menu/memory/fit/read.py BOOT_LOG KERNEL_LOG KIT_TAR_GZ` 将主分配、小块补充、`FIT1` 扫描、`FILL1` 最终布局和访客读回关联。记录可迁移候选、实际回收与迁移、耗时、宿主余量、8 核运行、桌面交互和退出后归还。分别判定安全和增益。8 GB 与 12 GB 真机仍待验证。
