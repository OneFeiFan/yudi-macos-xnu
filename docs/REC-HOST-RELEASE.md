# 访客已经异常停止时，手工释放宿主

下方原脚本仅适用 yudi 的橙狐 `917d5ad6`，控制脚本摘要由[操作工具](../tools/boot-menu/cpu-core/fault-release.sh)固定。默认失败处理仍为停止切换、保留原件和[离线记录](REC-OFFLINE-RECOVERY.md)。此工具不在启动菜单和日常关机路径中。不能用于还在运行、状态不明、仅仅卡住或等候超时的访客。

### 限定的另一组版本

橙狐 `0a98bb05` 与启动器 `c16a96c6` 配对时，使用[对应生成器](../tools/boot-menu/wifi/queue/bsd/stopped-host.py)输出的脚本替代下文的原脚本。执行 `python3 -IB tests/test_rec_wifi_bsd_stopped.py -v` 可离线检查识别条件。生成器沿用以下全部约束，并额外要求 A 槽、内核、KC、启动器、加载器和监护进程身份匹配，所有借页计数为零，日志中依次出现卸载 Data、panic 和指定的 PID 1 退出记录。

实机在切换至 `f64088b9` **之前**发生这次故障。完整故障副本和两次现场检查通过后，宿主正常卸载了空闲模块，保留了原失败回执。访客关机仍记为失败，尚不能据此判断是 Wi-Fi 或文件系统导致。这个工具不适用于后续版本。

### 无线介质版的停机现场

橙狐 `40b22255` 和启动器 `f64088b9` 在卸载 Data 后也出现了相同的 PID 1 退出。它所用的 [生成器](../tools/boot-menu/wifi/queue/media/stopped-host.py)固定这一组启动脚本、启动器、KC 与实测借页记录。累计借出和归还各两笔，共 32 KiB。停止时占用页数、所有者、等待和失败计数均为零。另外三个累计计数为 `begins=223`、`sync_fd=220` 和 `completed=3`。仅对本次完整记录匹配，不把其他活跃会话或计数缺失当作已归还。运行 `python3 -IB tests/test_rec_wifi_bsd_stopped.py -v` 验证两组过滤条件。仍须另查下面的故障副本、两次快照和会话归属。

此次故障副本核验通过，宿主释放时已正常卸载 XNU。橙狐在清理阶段读到已消失进程的 `cmdline`，`tr` 一直占用 CPU，维护工具到期返回 `residual`。只在核实子进程身份、父进程、已消失的目标和原始失败回执后，才单独结束失效的读取。随后另查所有者、模块、工作目录、固件路径、工作盘身份及原选择。保留关机失败和清理超时这两个结果，不能因之后启动成功改写结果。

## 先确定访客已停止

1. 仅限原启动会话请求正常关机后的 `monitor / failed / halt-unconfirmed`。现场保留内核、启动、加载器、停机前后快照和完整失败回执。用 `python3 -IB tools/boot-menu/cpu-core/exit.py BEFORE AFTER` 确认返回 2、`state=fault`。这仍然是失败。日志缺失或归属不明就停止。
2. 同一捕获标记之后必须依次出现唯一 XNU panic、stop_run、stage hook，且没有正常停机或重新启动标记。核对启动 ID、控制器、工作盘及固件路径。加载器和监护进程均退出，确认原 PID 消失。XNU 已停止执行，内核线程为零，借页状态 stopped=1，seq、pages、owner、wait_mask、failed 均为零，借出与归还计数一致。不得只依据一个退出码操作。
3. 保持设备接电、REC 已解密。禁止并发启动、升级、写盘及菜单操作。记录当前会话 `SESSION`、已选启动器的完整摘要 `LAUNCHER` 和磁盘身份。已核实的原盘、可恢复备份和旧运行包必须另留。下方副本可能包含同样的文件系统错误。

## 留下可核对的故障现场

以下仅展示本轮 50,000,000,000 字节测试盘的记录方式。只在以上条件成立后于 REC 的独占终端执行。`PARENT` 为已建好的私有目录，名称形如 `/data/local/tmp/.fki-extents-0123abcd-1228`。事先核实目录位于已解密的本机数据卷，有足够空间。失败时保留未完成副本，禁止将其用作恢复来源。密钥、磁盘、回执、地址与设备日志仅在私有位置保存。

```sh
set -eu
umask 077
r=/data/adb/yudi-macos
w=$PARENT
owner=${SESSION##*-}
case "$owner" in ''|0*|*[!0-9]*) exit 2;; esac
test "$SESSION" = "$(cat /proc/sys/kernel/random/boot_id)-$owner"
d=$(cat /sys/module/xnu/parameters/disk)
test "$(cat /sys/module/xnu/parameters/stop_run)" = 1
test "$(readlink -f "$d")" = "$d"
test "$(stat -c '%u:%g:%a:%h:%s' "$d")" = 0:0:600:1:50000000000
test "$(readlink -f "$w")" = "$w"
case "$w" in /data/local/tmp/.fki-extents-*) ;; *) exit 2;; esac
dest=$w/incident-$owner
test ! -e "$dest" && test ! -L "$dest" || exit 86
test "$(df -k /data|awk 'END{print $4}')" -ge 130000000
test "$(stat -c '%u:%g:%a' "$w")" = 0:0:700
sync
mkdir -m700 "$dest"
before=$(stat -c '%i:%s:%Y:%Z:%b' "$d")
cd "$dest"
echo "$before" >disk.identity
cp -p "$d.yudi/keystore.bin" ./keystore.bin
cp -p "$d.yudi/yudi-payload.img" ./yudi-payload.img
cp "$r/.recovery-result" ./result
cp "$r/active.conf" ./active.conf
date;cat /proc/uptime
echo local-copy-begin
cp -p "$d" work.img.part
sync
test "$(stat -c '%i:%s:%Y:%Z:%b' "$d")" = "$before"
test "$(stat -c %s work.img.part)" = 50000000000
date; echo local-copy-written
sha256sum "$d" >original.sha256
sha256sum work.img.part >checked.sha256
test "$(cut -d' ' -f1 original.sha256)" = "$(cut -d' ' -f1 checked.sha256)"
cmp "$d.yudi/keystore.bin" keystore.bin
cmp "$d.yudi/yudi-payload.img" yudi-payload.img
test "$(stat -c '%i:%s:%Y:%Z:%b' "$d")" = "$before"
mv work.img.part work.img
sed 's/work.img.part$/work.img/' checked.sha256 >SHA256SUMS
sha256sum active.conf result disk.identity keystore.bin yudi-payload.img >> SHA256SUMS
sync
date;cat /proc/uptime; head -1 SHA256SUMS;echo SAVED_FAULT_STATE
sha256sum SHA256SUMS
```

## 操作员确认

先在设备外保存上面最后一行的清单摘要 `PROOF`，核实与记录相同。`SNAP` 为设备上的 `dest` 完整路径。脚本依赖已经完成的逐字节摘要比较，检查清单、独立 inode、大小、原盘身份和小文件，不会再次读完整 50 GB。操作间若发生修改或中断，应重新核对。先仅执行检查。

```sh
adb -s "$SERIAL" shell -T sh -s -- inspect "$SESSION" "$LAUNCHER" "$SNAP" "$PROOF" \\
  < tools/boot-menu/cpu-core/fault-release.sh
```

只有 `REC_DRAIN_INSPECTED` 且操作员确认原会话已停、无需再保全进程现场时，才可把命令中的 `inspect` 换成 `release-host` 单独运行。它重取选择锁并重查身份，只对原桥和宿主发 TERM，等它们退出后在引用为零时正常卸载已停止的模块。旧控制器保留失败记录并自行清理。如果检查不通过，保留最新现场，不强制卸载，不修改回执。

## 2026 年 12 月 28 日记录

旧包 `fd25f84d` 的[关机异常](REC-HALT.md)发生在选择新包之前。上述步骤得到 `REC_HOST_RELEASED_AFTER_FAULT`，旧控制器返回 1，原失败回执未变。橙狐恢复，工作盘和故障副本已分开。原机预检通过后才允许单独操作启动菜单。未重启平板。这个结果只验证本次释放，关机问题仍未解决。

为避免校验带入的大量文件缓存，空闲时仅对这两份文件单独调用现有 `release-idle.c` 的 `POSIX_FADV_DONTNEED`。常规构建只能接受工作盘，另用 `-DYUDI_REC_INCIDENT` 编出的工具只能接受上述专用故障副本格式。两者均要求独占锁、实际 inode 及文件长度，不能在运行中使用。没有执行全局缓存清理。

在主仓运行 `python3 -IB tests/test_rec_fault_release.py -v` 检查回执乱序、串台、缺失、重复、文件名隔离和保护条件。测试不会连接平板。
