# 旧版 REC 关机故障记录

以下现场均来自历史版本。处理脚本绑定特定版本、会话和计数，已随旧方案退役。原始记录及脚本可在本地提交 `371ba5b` 中追溯。当前版本见[原生桌面](../tools/gpu-native/launch/README.md)与[只读退出检查](REC-CPU-EXIT.md)。

原控制器的失败回执应与对应会话保存在一起。访客身份、退出状态、工作盘是否写入或资源归属尚未核清时，保留现场，暂停释放和切换。故障副本可能包含文件系统错误，不能替代故障前已核实的备份。宿主恢复后仍保留原关机结论。

## 2026 年 12 月 28 日记录

- 橙狐 `917d5ad6` 下，旧包 `fd25f84d` 的[关机异常](REC-HALT.md)发生在选新包之前。保全工作盘副本后得到 `REC_HOST_RELEASED_AFTER_FAULT`。控制器返回 1，失败回执未变，橙狐恢复，没有重启平板。工作盘和故障副本的文件名隔离仍由[离线用例](../tests/test_rec_fault_release.py)检查。
- 橙狐 `0a98bb05` 与启动器 `c16a96c6` 在卸载 Data 后出现 panic 和 PID 1 退出。故障副本和两次现场检查通过后，空闲模块正常卸载。记录不足以确定 Wi-Fi 或文件系统是故障原因。
- 橙狐 `40b22255` 与启动器 `f64088b9` 再次出现相同退出。累计借出和归还各两笔，共 32 KiB，`begins=223`、`sync_fd=220`、`completed=3`。XNU 卸载后，读取已消失进程的 `cmdline` 导致 `tr` 空转，维护工具报告 `residual`。关机失败和清理超时分别记录。

## B13 首帧前的 bank_init 异常

26B123 A 槽启动器 `25be29c5` 在挂载前发生 ledger 故障。工作盘时间早于启动，共享帧为零，访客线程及加载进程已退出，借页计数均为零。原控制器留下 `monitor / failed / halt-unconfirmed`。该现场不能作为已挂载工作盘的恢复依据。

## 26B123 的收包完成回调故障

橙狐 `9e8e2654`、A 槽启动器 `ed4b68f1`、KC `efaf574d`、宿主模块 `f08e8b66` 在挂载后出现 `IOSkywalkPacketQueue.cpp:321`。当时 `seq=1` 和 `pages=1` 来自一笔尚未发放的请求。参见 [host-service.h](../source/xnulinux/fki-memory/host-service.h) 和 [host-loan.h](../source/xnulinux/fki-memory/host-loan.h)。单凭这两个字段无法证明可卸载。

本轮单独保全了 50 GB 故障工作盘，核对独立 inode 和完整摘要，保留了配套身份及失败回执。记录为 `RX_EXIT_RELEASED_ORIGINAL_FAILURE_PRESERVED`，三个旧模块、跟踪实例及固件路径均已释放，工作盘身份、原选择和失败回执未变。
