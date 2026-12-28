# 独立启动时核对内核与模块

本页记录启动检查的离线配对。后续实机使用了 Boot `691f9d17`，见[独立桌面合装](REC-JOINT-DAY.md)。本页早期的 `e2210eff` 仅作为构建输入。使用[补充分配](REC-FIT.md)的内核时，须同时核对配套运行包。

## 为什么刷完 Boot 不能直接换模块

两版 Linux 都显示 `5.10.272`。刚写入分区时，内存里运行的仍是原内核。新模块需要新增的 `fki_contig_fill`。原内核缺少它。旧模块在新内核上的导入版本全部匹配，但不会调用新接口。

| 组成 | 上次实机 | 带启动检查的离线候选 |
| --- | --- | --- |
| 当前槽 Boot | `4a478ef8` | `691f9d17` |
| Linux 构建 ID 开头 | `53353d0e` | `d8e7b436` |
| xnu.ko | `7a95182f` | `dcc64878` |
| REC 运行包 | `1b570cd7` | `69a5f3e2` |
| 橙狐、访客 KC | `917d5ad6`、`65cd6ba2` | 保持原样 |

`boot-probe.sh` 在计算内存预算、准备工作盘和装载模块之前核对橙狐环境、解密状态和槽位，并对下列三项检查完整 SHA-256。

1. `/sys/kernel/notes` 中的运行内核标识。已核对本次 `vmlinux` 的 `__start_notes` 至 `__stop_notes` 共 60 字节，与 Image 中唯一一份内容一致。
2. `ro.boot.slot_suffix` 指向的 `/dev/block/by-name/boot_a` 或 `boot_b`。要求块设备与完整镜像匹配。
3. 运行包自己的 `modules/xnu.ko`。仍走已有的文件清单、工作盘、内存和固件检查。

`start.sh --check` 仅检查包内容，允许先暂存，也允许切回旧 Boot 后恢复旧运行包。选择、橙狐预检及实际启动都会检查当前组合，无持久化的“通过”标记。找不到标识或读取失败时保留原选择。真实橙狐对 `/sys/kernel/notes` 的读取权限、完整分区散列的耗时和错误提示仍需实测。

## 离线构建与恢复演练

先按[内存候选说明](REC-FIT.md#离线复现)生成与原机配套的 `W`。需要自备成套私有输入。以下操作不连接平板，不写系统盘。命令中 `C` 指已验证的旧运行包，`R` 指配套的原版橙狐构建目录。完整演练另需 bubblewrap、BusyBox、lz4、Linux 用户命名空间和可用的临时空间。

```bash
set -euo pipefail
umask 077
P=tools/boot-menu/memory/fit/start
W=out/rec-memory-fit-1228
C=out/rec-fki-timing-1228/paired
R=out/rec-airfix-1228/native
B=out/rec-fit-start-local
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_fit_start.py -v
python3 -IB tests/test_rec_fit_receipt.py -v
python3 -IB "$P/kit.py" "$W" "$R" "$B/final"
python3 -IB tests/test_rec_fit_live.py out/dual-boot/device-20261212/android.img \
  "$C" "$W" "$R" "$B/final"
```

`kit.py --check "$W" "$R" "$B/final"` 可复核已有包。安装器从已核对的配套派生，只改启动探针及其摘要。输出的 `final/pair.json` 记录实际哈希。运行包内 80 个文件相比直接前身只改探针。对照实机旧包，另改模块和对应的 `REC-INPUT.json`。复用 77 个文件，实测离线增量 261990 字节，归档时间等因素可能让压缩体积和哈希不同。

演练用原始的两个 Boot 文件、内核 notes、REC 的 18 个文件、两个运行包与实际选择脚本。隔离目录内模拟 Android 属性、硬件节点、内存、工作盘 inode 及容量，块设备类型检查用普通镜像文件代替。覆盖旧版选择、增量暂存、未重启和错槽拒绝、新版选择、橙狐预检、检查之后启动条件发生变化、恢复原 Boot 后经原选择器恢复旧包。未加载任何内核模块。没有验证实体设备断电恢复或访客性能。

## 实机取证

先确认能恢复旧 Boot、旧运行包和工作盘。访客退出和回收状态不明时，不强行卸载或切换。保持原 REC 和 KC，单独核对本轮内存变化，避免同时换用无线或关机诊断版本。旧 Boot 恢复后若新版仍被选择，可经原有已核对的恢复入口切回 `1b570cd7`。这一步只还原运行包选择，不能刷回 Boot。

保留同一次启动生成的原名 `*.boot.log` 和 `*.kernel.log`，用以下命令读取。

```bash
python3 -IB "$P/read.py" "$LOG/$SESSION.boot.log" "$LOG/$SESSION.kernel.log" "$B/final"
```

要求运行包与实际启动回执相符，回执先于预算，启动 ID、会话和内核日志时间线一致。缺少访客读回时显示 `guest_unconfirmed`。即便 `status=paired`，也只说明此次分配与访客读数一致。是否真正多拿到内存、能否正常交互、退出后是否归还都要另行记录。
