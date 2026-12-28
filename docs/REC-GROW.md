# 用独立副本准备 APFS 扩容

**交付范围**　可以在离线电脑上从已验证的冷副本创建新的维护副本，保留三个分区的全部内容并在主容器后腾出连续空隙。可以为这份副本生成只适用于本次配对的 REC 选择脚本、访客只读探针和容量计划。没有写入实际镜像，也没有证明 macOS 已能扩容。访客探针没有写入操作。

[前一轮布局记录](REC-RESIZE.md)显示 50,000,000,000 字节镜像内的主分区后紧贴约 5 GiB 的 Recovery。例中增加 8 GiB 后，镜像长 58,589,934,592 字节。主 APFS 仍为 44,107,001,856 字节。新空隙为 8,589,934,592 字节，理论上届时主容器上限为 52,696,936,448 字节。**未分配空间尚不能保存文档。** 实际可用量必须另外检查。

## 为什么需要维护副本

现有[启动器](../tools/device-launch/boot-probe.sh)把安装盘设为只读，只有工作盘可写。普通选择器禁止在更新时更换工作盘；[正式扩容配对器](../tools/boot-menu/storage/resize/pair.py)还要求主 APFS 已扩好。若要在访客内查询 Apple 工具能否使用新增空隙，就需要单独的维护入口。该入口只接受由原盘的冷副本精确重建的布局，不能选择任意别的镜像。

## 离线准备

当前只在合成小盘上跑过。以下是后续授权时的调用接口，暂勿用真实工作盘试运行。需要 Linux、本地私有目录、Python 3.10 以上、支持 `O_NOATIME`、预分配和硬链接的文件系统，以及足够容纳独立完整副本的可用空间。必须保留原盘、最新冷副本、可验证的摘要和对应的 `.yudi` 状态。确认用户已保存工作、系统正常停机且镜像没有挂载。不要用旧备份代替刚停机的内容。

```sh
set -eu
umask 077
d=tools/boot-menu/storage/resize
p="$PWD/out/rec-grow-1228"
mkdir -p "$p"
python3 -IB "$d/grow.py" "$cold" --cold-sha256 "$recorded_digest" \
  --new-copy "$p/maintenance.raw" --add-mib 8192 --reserve-mib 4096
```

[创建工具](../tools/boot-menu/storage/resize/grow.py)要求调用者明确给出新增量及额外预留量。上述 4 GiB 预留只是示例。此值针对电脑输出卷，平板仍须独立确认完整副本所需的可用空间。源文件仅以只读方式打开，预期 SHA-256 取自事先保存的冷副本记录。

1. 读取原盘几何，要求保护 MBR、镜像两端的 GPT、三个容器和卷组均符合已知布局。拒绝已经存在空隙或分区和容器大小不符的半成品。
2. 在新目标目录下独占创建 0600 临时文件，按最终大小预分配，仅修改保护 MBR 的扇区数、两份 GPT 表头的长度相关字段、Recovery 起止、表位置和校验值。空隙填零。原空隙、分区 GUID、标签、属性及所有 APFS 字节原样保留。未插入任何标识。
3. 同步后重新解析新镜像，并回读整盘核对目标 SHA-256。检查源摘要和文件身份，使用硬链接原子发布新路径，不替换同名文件。成功返回 `phase=gpt_only`。若中断或目录同步失败，可能留下未确认文件，不能凭文件存在认定成功，也不会自动断点续写。请保留现场，未核实前不要清理。

## 配对与退路

准备阶段还需为平板上的副本独立分配路径、inode 和状态，核实初始整盘摘要。新旧版本使用[同一组启动输入](REC-RESIZE.md#配对前的输入)，只重做新盘绑定。该过程涉及真实传输，尚未开展。旧盘和候选均不得在此期间启动。新旧应用和驱动必须完全配对，不允许趁换盘更换内核。

```sh
python3 -IB "$d/maintenance.py" \
  --installer out/rec-storage-first-image/installer --image "$same_recovery_dir" \
  --old-kit "$previous_prepared" --new-kit "$candidate_prepared" \
  --old-raw "$cold" --new-raw "$p/maintenance.raw" --output "$p/private-maintenance"
(cd "$p/private-maintenance" && sha256sum --strict -c SHA256SUMS)
```

[维护配对器](../tools/boot-menu/storage/resize/maintenance.py)复用现有启动包及恢复镜像配对检查。示例中的 `--installer` 仅适用于已锁定的八件首取版；六件版省略该项。它对原始输入重新推导目标整盘摘要，核对新盘每个字节，包括空隙、主 GPT 和备用 GPT。此步骤需要额外完整读盘。

| 私有产物 | 用途 |
| --- | --- |
| `capacity.json` | 保存两份启动器摘要、盘路径、inode、长度、初始整盘摘要、目标容量和 Recovery 位置。恒定 `grow_authorized=false`。 |
| `select-maintenance.sh` | 只接受 `select-maintenance NEW_LAUNCHER_SHA OLD_LAUNCHER_SHA` 和 `restore-original NEW_LAUNCHER_SHA OLD_LAUNCHER_SHA`。使用同一恢复环境、原选择锁和已绑定的两份完整摘要。 |
| `guest-probe.sh` | 只读核对工具，不包含宿主文件路径、inode 或整盘摘要。含本地卷标识，应私下传输。 |

请将输出保留在私有位置，不随源码发布。选择器只切换启动配置，不写工作盘或自动启动。维护引导本身仍然可能写入候选盘。必须事先确认可以在停机后再次使用同一份脚本恢复原配置。标准菜单不能跨盘回退，不能用菜单代替专用脚本。若已在候选里产生新文件，恢复原盘不会迁移这些文件。维护选择也不会自动到期或自动回退。

## 访客检查和未过项

将来在确认已处于本次独立副本的环境下，使用 `/bin/sh guest-probe.sh --limits`。若在单独受控的 Apple 维护流程中完成扩容，使用 `/bin/sh guest-probe.sh --verify` 检查总量和用户卷可用量。必须保留原盘和独立恢复入口。

- [探针](../tools/boot-menu/storage/resize/guest-probe.sh.in)从 `/System/Volumes/Data` 获取当前卷和容器。按物理存储区标识找到整盘，不写死 `disk0`。核对卷 UUID、分区 UUID、单一存储区、整盘字节数、Recovery 大小、主分区和 APFS 容量。仅在通过这些条件时才能询问 `diskutil apfs resizeContainer <设备> limits`。
- `limits_match` 仅表示读到精确匹配的当前容量和可扩展上限。`capacity_match` 表示分区、物理存储区、容器上限和 Data 总容量都达到目标，另报告当时的 Data 可用 KiB。若缺少工具、权限、服务或字段，或只返回近似容量，一律报告未知。没有读数时不能推断可扩容。
- 本机离线条件下没有 macOS 的 `diskutil`。仓库中[Apple 侧制盘脚本](../source/xnulinux/scripts/mk-macvm-disk.sh)使用的是外部 macOS 的镜像工具，无法据此断言访客具备可用的磁盘管理服务、权限或同样的输出字段。使用替身只能验证检查逻辑。
- 原盘和候选盘的整盘大小不同，能排除未扩容原盘。GPT 和卷身份保留，需要宿主凭证才能识别相同尺寸、相同 UUID 的其它克隆。现有访客没有可查询本次宿主路径、inode 和激活摘要的可靠接口。因此未提供自动写入，未手工修改 APFS 元数据。尚需验证停机冷复制、实际维护选择和恢复、Apple 原生工具的能力、恢复分区可用性、重新检查文档内容及重启持久性。正式配对仍按[原有严格条件](REC-RESIZE.md)处理。

## 本次离线证据

```sh
umask 077
mkdir -p out/rec-grow-1228
TMPDIR="$PWD/out/rec-grow-1228" nice -n 19 python3 -IB tests/test_rec_grow.py -v
```

[14 项独立用例](../tests/test_rec_grow.py)分批通过。使用原有 201 KiB 合成盘，不修改任何 APFS 元数据。新盘真实文件回读与预期逐字节相同，`sgdisk --verify` 通过。覆盖空间不足、同步失败、短写、读回损坏、冲突发布、源摘要错误、旧版选择限制、维护切换和丢失候选后的恢复、Apple 读数不匹配以及拒绝写入动作。`out/rec-grow-1228/first.log` 为前 11 项，`binding.log` 为计划和拒写 2 项，`cli.log` 为命令行生成和校验 1 项。组合测试仅将真实恢复镜像检查替换为记录调用，Apple 命令也使用合成替身。未执行真实镜像整盘散列或复制，临时试验文件已回收。
