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

## B13 首帧前的 bank_init 异常

[限定检查脚本](../tools/boot-menu/wifi/native/ledger-exit.sh)只识别 26B123、A 槽、启动器 `25be29c5` 在挂载前的这一种启动故障。不能用于普通关机、疑似失去响应、停机崩溃、其他包或其他控制器。不要改旧版释放脚本的摘要、套用旧会话记录或伪造正常停机。

1. 先保留选择记录、原版及可恢复备份、失败内核栈、回执和进程状态。只有同轮的 XNU panic、指定的 ledger 故障地址和阶段返回完整出现，未进入挂载且工作盘时间早于启动、共享帧为零、加载及监督进程退出、访客线程消失、stop_run 与 stopped 为 1、全部借页计数为零，才使用本路径。该判据不适用于已经挂载或可能写过盘的会话。这里沿用既有备份，不访问密钥库，不复制工作盘。
2. 在独占且已解密的橙狐中保持接电。主机端将脚本通过标准输入送给 `adb -s "$SERIAL" shell -T sh -s -- capture "$OWNER" -`。OWNER 取自当前会话末尾的控制进程号。捕获结果只在私有记录中保管。以下各模式传同一 OWNER 和 capture 产生的凭据，任何不匹配立即停下。
3. 每次先征得用户明确同意。仅在原控制器处于监视中且没有停止请求时使用一次 `request`。由原控制器运行正常的停止流程。如果加载器已退出，原控制器会拒绝普通停机并保留 `monitor / failed / halt-unconfirmed`。结果不一致时停止，不自动重试。
4. 分开运行只读 `inspect`。确认原控制器的失败回执和同轮凭据有效，保全完成且已获许可后才可使用 `release-host`。仅向身份匹配的显示桥及宿主服务发送 TERM，检查无引用才正常卸载已经停止的 XNU。橙狐自行退出并清理本轮运行标记、套接字和跟踪实例。任一步未通过就保留现场，不强制处理。即使清理通过，本轮仍是启动失败，不计入正常停机。
5. 复核模块、工作目录、固件路径、工作盘身份及失败回执。恢复选择是单独的授权操作。保存并核对选择器即将消耗的回退记录，使用 `restore-reviewed` 指定准确的当前与前版摘要。核对选择后仅做橙狐预检，后续启动按手册另行处理。


## 26B123 的收包完成回调故障

[rx-exit.sh](../tools/boot-menu/wifi/native/rx-exit.sh) 只适用于橙狐控制器 `9e8e2654`、A 槽、启动器 `ed4b68f1`、KC `efaf574d` 和宿主模块 `f08e8b66` 这一组。它只识别已挂载后的 `IOSkywalkPacketQueue.cpp:321` 和指定的两帧回收栈。不能处理后续的 Linux 宿主重启、普通停机、其他异常或尚在运行的访客。旧检查脚本与各自的通过标准保持不变。

[host-service.h](../source/xnulinux/fki-memory/host-service.h) 的 seq 和 pages 来自 offer。请求一页后，若访客在实际借出前退出，两个字段可以同时为 1。此时 grants、bytes、owner、wait_mask、failed、begins、sync_fd、completed、returned 必须全部为零。单凭这组数字不能证明可卸载。已发放的页会固定模块引用，例见 [host-loan.h](../source/xnulinux/fki-memory/host-loan.h)。用 `python3 -IB tests/test_fki_extents.py -k test_gpu_submit` 验证待发放和已发放两个分支，用 `python3 -IB tests/test_rec_rx_exit.py -v` 核对异常顺序、计数与释放顺序。

1. 先按上文保存两次只读采样、选择记录、启动记录、正式失败回执及故障栈。核对退出检查器返回 2，状态为 fault，所有访客线程、加载与监督进程已退出。保留原盘、既有备份和配套文件。没有正常停机记录，仍按失败处理。
2. 经单次许可，在平板已解密的数据卷私有目录 `/data/local/tmp/.fki-extents-ed4b68f1-1230/incident-OWNER` 保全独立的 50 GB 工作盘副本。原盘身份须保持不变，两个 inode 不同，两次完整 SHA-256 相同。配套载荷仅在本地比对，密钥库保持原位且不读取。此副本只用于保全故障现场。不能替代故障前已验证的备份。
3. 以 `stat -c '%i:%s:%Y:%Z:%b'` 记录工作盘和故障副本的 disk.identity、copy.identity。在 metadata.sha256 记录 active.conf、result、disk.identity、copy.identity、yudi-payload.img 的摘要。SHA256SUMS 首行为 work.img 的摘要，后续为完整 metadata.sha256。先将 result 和 SHA256SUMS 的摘要分别保存在设备外作为 RECORD 和 PROOF。
4. 仅从已核验的主仓将脚本经标准输入送入指定设备的 `sh -s -- inspect OWNER RECORD PROOF`。OWNER 是原控制进程号。检查器核对当前启动、回执、工作盘、内核、用户空间和两个端点的归属。只有出现 RX_EXIT_INSPECTED 且已获操作许可，才可单独执行 `release-host` 模式。它正常结束本轮显示桥和宿主服务，再核对会话、内存申请、引用数为零及无依赖模块，之后才能正常卸载 XNU。任一步不符即停。禁止强制归零、套用其他版本回执或修改旧工具。
5. 本次实机得到 RX_EXIT_RELEASED_ORIGINAL_FAILURE_PRESERVED。原控制器自行清理，三个模块和跟踪实例消失，固件路径释放，工作盘身份、原选择和失败回执未变。切包仍是单独动作。
