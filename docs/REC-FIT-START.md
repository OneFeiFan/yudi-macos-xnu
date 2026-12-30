# 独立启动时核对内核与模块

本页记录启动检查的离线配对。后续实机使用了 Boot `691f9d17`，见[独立桌面合装](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-JOINT-DAY.md)。本页早期的 `e2210eff` 仅作为构建输入。使用[补充分配](REC-FIT.md)的内核时，须同时核对配套运行包。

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

## 离线回放

历史候选的生成器与旧安装演练已退出。版本来源可在提交 `cffb2de92319` 的本页查阅。当前配套见[宿主内核](KERNEL.md)。现有 [FIT1 读取器](../tools/boot-menu/memory/fit/start/read.py)只核对历史回执，不装配运行包。

使用 `python3 -IB tests/test_rec_fit_receipt.py` 可离线检查正常、错配、缺失和乱序的回执。

## 实机取证

先确认能恢复旧 Boot、旧运行包和工作盘。访客退出和回收状态不明时，不强行卸载或切换。保持原 REC 和 KC，单独核对本轮内存变化，避免同时换用无线或关机诊断版本。旧 Boot 恢复后若新版仍被选择，可经原有已核对的恢复入口切回 `1b570cd7`。这一步只还原运行包选择，不能刷回 Boot。

将 `RELEASE` 指向已保留的 FIT1 配套目录，其中须有 `pair.json` 和 `prepared/`。保留同一次启动生成的原名 `*.boot.log` 和 `*.kernel.log`，用以下命令读取。

```bash
python3 -IB tools/boot-menu/memory/fit/start/read.py "$LOG/$SESSION.boot.log" "$LOG/$SESSION.kernel.log" "$RELEASE"
```

要求运行包与实际启动回执相符，回执先于预算，启动 ID、会话和内核日志时间线一致。缺少访客读回时显示 `guest_unconfirmed`。即便 `status=paired`，也只说明此次分配与访客读数一致。是否真正多拿到内存、能否正常交互、退出后是否归还都要另行记录。
