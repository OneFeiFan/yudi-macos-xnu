# 内存、性能、扩容与诊断工具

当前维护工具只允许从 GRAPHICS 为 native 的运行包派生配置。遇到旧图形标记、旧服务或缺少标记会拒绝操作。[独立启动试验包](../tools/gpu-native/launch/README.md)仍在验证中。以下设备端流程须等原生启动链和完整运行包验收后使用。

```bash
python3 tools/boot-menu/rec-tools/pack.py out/yudi-tools
adb push out/yudi-tools /data/adb/
adb shell sh /data/adb/yudi-tools/yudi.sh status
```

自动执行需要[设备树的 0010 补丁](https://github.com/OneFeiFan/device_xiaomi_yudi)。没有它时，每次启动前手动运行 `yudi.sh prep`。准备失败不影响启动。

| 命令 | 作用 | 何时生效 |
| --- | --- | --- |
| `perf fast`、`balanced`、`stock` | 流畅优先、均衡、不调整。选择会记住 | 立即 |
| `ram auto` | 自动把尽量多的内存给 macOS。运行一次即可 | 下次启动 |
| `ram` | 查看当前预留和上次的实际余量 | |
| `ram default` | 恢复运行包原来的固定预留 | 下次启动 |
| `disk plan` | 查看系统盘大小和可扩展空间 | |
| `disk grow 64` | 系统盘增加 64 GB，最少 8 GB | 需再执行提示的命令 |
| `disk rollback` | 撤销扩容。macOS 用上新空间后不能再撤销 | 下次启动 |
| `share on`、`off` | [共享安卓文件夹](REC-SHARE.md)，默认开启 | 下次启动 |
| `report` | 生成一份隐去网络名称和设备地址的诊断文件 | |

## 性能

安卓每次开机运行厂商脚本 `init.kernel.post_boot-cape.sh`，设置 CPU 调速器、调度阈值、L3、LLCC 与内存带宽。橙狐不运行它，这些都停在内核默认值。工具直接执行平板 vendor 分区里的原文件，不随仓库分发。已核对 OS3.0.6.0 的版本不启用交换空间，启动器不接受交换空间。

之后再做三处修正：关闭核心暂停，因为 XNU 的每个 vCPU 固定在一个核心上；提高 CPU 最低频率；GPU 最低档不低于 400 MHz。

## 内存

`ram auto` 不分档位。macOS 的内存在启动时一次定好，运行中不能再增减，所以工具每次使用都记录平板侧的最低余量，据此决定下一次留多少：

- 目标是平板最紧张的时候仍有 1024 MiB 可用，其余都给 macOS。
- 取最近 8 次、每次 15 分钟以上的使用中要求最高的一次。
- 预留每次最多减少 512 MiB。需要更多时立即加回。
- 余量不足时异常结束，额外加 512 MiB。启动没有成功，加 256 MiB。
- 预留始终在 2048 到 4608 MiB 之间，另加空闲的 CMA。原规则固定为 3072，所以不够用时也能比原来留得更多。macOS 上限 12288 MiB。记录损坏或缺失时按原来的规则。

第一次与原规则相同。规则按启动时的实际空闲量计算，不写死机型容量：

| 机型 | 清理后空闲 | 首次 | 最多 |
| --- | --- | --- | --- |
| 16 GB，实测记录 | 12.5 GiB | 8.0 GiB | 9.0 GiB |
| 16 GB，12 月 28 日日志，未清理 | 10.1 GiB | 5.75 GiB | 6.75 GiB |
| 12 GB，按同样的其他占用推算 | 8.5 GiB | 4.0 GiB | 5.0 GiB |
| 8 GB，同上 | 4.5 GiB | 不能启动 | 不能启动 |

“最多”是上限，不是预期。[已有实测](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-COMPACT.md)中 macOS 为 8 GiB 时，宿主显存峰值约 1.9 GiB，干净文件缓存最低约 1.6 GiB，空闲页最低 0.17 GiB。按这组数推算，16 GB 机型大约只能再多 0.5 GiB。启动前清理缓存带来的差别更大。余量按 `MemAvailable` 减去 `CmaFree` 计算，因为空闲的 CMA 大多数用途用不上。每次启动前先释放文件缓存，记录在 `sessions.log`，断电也会留下最后一次快照。

启动脚本只读取一个预留值，并自行检查范围，其余启动检查不变。**连续几次轻度使用后突然运行大型程序，平板侧仍可能不够用。** 遇到后会自动多留。

### 交换文件

macOS 的内存交换在这张系统盘上一直没有真正工作。12 月 28 日的日志中，内核显示交换已开启，但第 99 秒报 `Failed to open swap file 30`，即只读文件系统。系统把交换文件放在 `/System/Volumes/VM`，正常的 Mac 有专门的 VM 分区，这张盘没有。

在 macOS 终端运行一次即可，不需要重编：

```bash
sudo sh yudi-swap.sh          # 或 curl -fsS http://192.168.77.5/swap | sudo sh
sudo sh yudi-swap.sh undo     # 取消
sh yudi-swap.sh status        # 查看用量
```

[脚本](../tools/boot-menu/rec-tools/host/macswap.sh)把位置改到数据分区的 `/private/var/vm`，当场生效，并写入 `/etc/sysctl.conf`。启动日志证实系统在第 56 秒应用这个文件，早于第一次尝试。没有新建 VM 分区，因为分区可能在关机时被提前卸载，而系统仍在使用其中的内容，此前的关机崩溃就是同类原因。

内核源码限定最多 5 个文件，每个 1 GB，存放压缩后的数据。交换能避免内存用尽，速度远低于内存。交换内容没有另外加密，依靠平板存储本身的加密。

## 扩容

恢复分区复制到新的末尾，更新分区表，原数据不移动。每个写入步骤断电后都能用 `disk rollback` 还原。镜像保持稀疏，只在 macOS 写入时占用平板存储，安卓侧至少留 20 GB。随后在 macOS 终端执行：

```bash
sudo diskutil apfs resizeContainer disk0s2 0
```

**扩容前请备份 macOS 里的重要文件。** 这条命令能否在当前系统中在线完成，尚未验证。失败时可以撤销扩容。

内存和磁盘设置写在带摘要的运行包里。工具从当前运行包派生一份，交给原有的选择脚本核对和切换，原运行包不改动。

## 内核断言

`XNU_ASSERTIONS=0` 重建 KC 时去掉内核开发版的 `assert()`、读写锁属主记录和进程引用回溯，移植自 [xnulinux #203](https://github.com/AFK-surf/xnulinux/commit/88decfe85160f39afa5c5f612212808c865b4c05)。这些检查由每次系统调用和缺页承担。会触发完整编译。已在 xnu-12377.121.6 加全部现有补丁的源码上确认可以应用和还原，未编译。

## 离线验证

```bash
(cd tools/boot-menu/rec-tools/host && go test ./...)
sudo YUDI_DEVICE_TREE=设备树目录 YUDI_VENDOR_SCRIPT=厂商脚本 python3 -IB tests/test_rec_tools.py
K27_SOURCE=源码目录 python3 -IB tests/test_rec_assertions.py
```

**未验证：** 真实内核节点对这些数值的反应、发热与续航、档位在大型应用下的余量。
