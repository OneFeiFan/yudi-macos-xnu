# 橙狐启动前后的内存去向

实机 16 GB，A 槽 `boot` 摘要 `4a478ef8`。无 `mem=8G`，固定预留与映射计数为零。Linux 读出 `MemTotal=15881200 KiB`，桌面确认 8 个 CPU 都在运行。前两次目标 8960 MiB，均交给 macOS 7936 MiB。[最近一次](REC-EXTENTS.md#实机结果)目标 10496 MiB，实收 7616 MiB，差额 2880 MiB。剩余物理内存还要供 Linux、驱动、显示和共享缓冲使用。8 GB、12 GB 机型未实测。

## 两条分配路径

- 本机设备树的 14 个可复用区域合计 1096 MiB，和 `CmaTotal=1122304 KiB` 一致。只有 `linux,cma` 标记为默认，容量 32 MiB。显示、音频等专用区域各有归属，不能把全局 `CmaFree` 当作一个连续、全供访客使用的区域。
- 配套 Linux 5.10.272 的 `drivers/fki/fki_main.c` 中，`fki_contig_alloc` 只在请求至少 64 MiB 时尝试 `dma_contiguous_default_area`。32 MiB 的默认池没有任何单次请求能满足这个入口。该判断只适用于这组启动配置。
- 此后仍走 `alloc_contig_pages`。较小的申请直接走这条路径。`mm/page_alloc.c` 的 `pfn_range_valid_contig` 排除离线、跨区、保留、有引用及 Huge 页。总空闲量、可回收量、伙伴系统的高阶块之和都不能直接换算成一次可以分配的容量。未确定具体阻断页的所有者。
- 同一 Linux 启动内四次启动访客，前三次见[实机分配记录](REC-ALLOC-READBACK.md)，最后一次见[分组小块](REC-EXTENTS.md#实机结果)。每次都有 launch、wifi、host、budget、prepared、owned 六个样本。表中均为 KiB。

| 运行包 | launch 空闲 | prepared 空闲 | launch 至 prepared 的其他可回收量 | prepared 的 CmaFree |
| --- | ---: | ---: | ---: | ---: |
| 648afaff | 12409216 | 12607268 | 1328920 → 1328920 | 456300 |
| 4f7b4bfc | 11512464 | 11708556 | 1962184 → 1962184 | 312284 |
| fd25f84d | 11503072 | 11699536 | 1919320 → 1919320 | 669028 |
| 1b570cd7 | 13075436 | 13268452 | 685960 → 685960 | 665048 |

`fs/proc/meminfo.c` 中 `KReclaimable - SReclaimable` 对应 `NR_KERNEL_MISC_RECLAIMABLE`。四次都在启动无线和宿主图形进程前已有这笔计数，经过它们时无净增量。还不能推断全由某个驱动占用，也不能保证立即回收。不要把它、CMA 或页缓存重复加到空闲量上。

相对上次，最后一次 prepared 空闲增加 1568916 KiB，其他可回收量减少 1233360 KiB，访客主分配却少拿了 320 MiB。期间有异常退出、保全故障盘和定向释放文件缓存。不能视为仅改一项变量的性能对照。

## 配套

仅供离线构建。需要[现有安装材料](REC-STORAGE-FIRST.md)和[小块模块及派生安装器](REC-EXTENTS.md#配对构建及验收)，先按该页生成 `T`。所有私有输入自行保管。沿用原有 8 核、保护线、显示和网络包，不含新无线控制器实验。下面的两个组合分别校验，不可混用。

```bash
N=out/rec-airfix-1228/native
P=out/rec-storage-first-pair/candidate
S=out/rec-join-1228/local-set
prepare() {
  kit="$1/installer"
  python3 -IB "$kit/prepare.py" --rec-tune --rec-all-cpus --rec-cache "$kit/rec-memory" \
    --rec-state private/independent-1227 --firmware "$S/firmware" --output "$1/prepared" \
    --rec-guest "$S/guest" --rec-inputs "$S/bridge" "$2" "$S/pen" "$S/scan" \
    --rec-wlan out/rec-wifi-return/guest --rec-files --rec-power out/rec-shift-1228/power \
    --rec-switch "$3" --rec-desktop-wifi "$N/guest" out/rec-desklife-1228/ui
  python3 -IB "$kit/rec/tools/boot-menu/rec-local.py" --check-pair "$2" "$1/prepared"
}
prepare "$T" "$N/image" "$N/projection"
D="$T/window"
mkdir "$D"
first=tools/boot-menu/storage/first
python3 -IB "$first/bind.py" 1b570cd7 "$T/installer" "$P" "$D/installer"
bash "$first/image.sh" ../yudi-orangefox/orangefox_16 out/fox-image-1227/candidate/objects \
  "$N/image" "$P" "$D/image" --boot-window
prepare "$D" "$D/image" "$P/projection"
```

| 用途 | recovery | 运行包 | 实机状态 |
| --- | --- | --- | --- |
| 前一版，8 MiB 下限 | 917d5ad6 | fd25f84d | 已启动 |
| 仅换运行包，2 MiB 下限 | 917d5ad6 | 1b570cd7 | 桌面，实收 7616 MiB |
| 含首取空间助手及早期记录 | eb453087 | f9fa9ed3 | 离线配对 |

新采样采用现有 init 的 `copy`。解包核对 4422 条 newc 记录，相对空间助手的 `670b545b` 仅改 `system/etc/init/hw/init.rc`。通过 `host_init_verifier`，新 CPIO 摘要 `7a7be425`。镜像及运行包核对 18 个 ramdisk 条目和 80 个运行文件。尚未证明实机三个触发点都能读到数据。使用这套镜像前保留旧镜像与它的配套包，若启动或解密异常须成对恢复。日常不启用采样。

## 读取

`init` 在 /tmp 挂载后执行，`services` 在默认服务组启动前执行，`decrypted` 在用户 0 解密属性变为 1 时执行。每阶段记录开始与结束的 uptime、启动标识、meminfo 与 buddyinfo。只写 root 专用的临时目录，不增服务。ADB 可稍后连接，但**必须在下次重启前导出**。禁止公开原始启动标识。

```bash
python3 -IB tests/test_rec_memory_window.py -v
r=tools/boot-menu/memory/window/read.py
# 可只读以往同一会话、同一目录的两个文件
python3 -IB "$r" --memory "$MEMORY_LOG" --boot "$SESSION_BOOT_LOG"
# 仅在采样版橙狐实机运行后使用，PRIVATE 为新建的本地私有目录
adb -s "$SERIAL" pull /tmp/yudi-memory "$PRIVATE/"
python3 -IB "$r" --early "$PRIVATE/yudi-memory" --memory "$MEMORY_LOG" --boot "$SESSION_BOOT_LOG"
```

也可单用 `--early`。采样阶段缺失、跨启动、顺序错误、单次窗口超过 1 秒或页尺寸不符时拒绝合并。采样值并非原子快照。当前仅按本机 4 KiB、11 阶伙伴表计算 Normal 区 2 和 4 MiB 空闲块。输出的连续可分配容量保持未知。新镜像同时包括首取空间助手，因此用同镜像内各阶段差值判断变化，不能把跨镜像差值全算作采样开销。
