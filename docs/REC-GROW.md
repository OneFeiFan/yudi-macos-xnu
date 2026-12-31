# 用独立副本准备 APFS 扩容

离线工具可在冷副本上核对分区、为主容器后方预留连续空间，并生成容量计划与只读探针。旧 B13 的切换脚本已退役。实际工作盘未改动，macOS 能否扩容仍待验证。

[前一轮布局记录](REC-RESIZE.md)显示 50,000,000,000 字节镜像内的主分区后紧贴约 5 GiB 的 Recovery。例中增加 8 GiB 后，镜像长 58,589,934,592 字节。主 APFS 仍为 44,107,001,856 字节。新空隙为 8,589,934,592 字节，理论上届时主容器上限为 52,696,936,448 字节。**未分配空间尚不能保存文档。** 实际可用量必须另外检查。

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

[容量核对模块](../tools/boot-menu/storage/resize/maintenance.py)保留布局比较、容量计划及访客探针模板。它不生成选包脚本。工具核对软件身份、卷组、独立文件、原盘和候选的长度及预期摘要，输出的计划不授权写入，也不证明访客已从候选启动。旧 B13 选择器和普通更新路径均不适用于当前扩容。

## 访客检查和未过项

模板中的 `--limits` 仅查询扩容上限。`--verify` 用于核对已完成扩容的容量。两个模式都不会写入 APFS。

- [探针](../tools/boot-menu/storage/resize/guest-probe.sh.in)从 `/System/Volumes/Data` 获取当前卷和容器。按物理存储区标识找到整盘，不写死 `disk0`。核对卷 UUID、分区 UUID、单一存储区、整盘字节数、Recovery 大小、主分区和 APFS 容量。仅在通过这些条件时才能询问 `diskutil apfs resizeContainer <设备> limits`。
- `limits_match` 仅表示读到精确匹配的当前容量和可扩展上限。`capacity_match` 表示分区、物理存储区、容器上限和 Data 总容量都达到目标，另报告当时的 Data 可用 KiB。若缺少工具、权限、服务或字段，或只返回近似容量，一律报告未知。没有读数时不能推断可扩容。
- 本机离线条件下没有 macOS 的 `diskutil`。仓库中[Apple 侧制盘脚本](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/scripts/mk-macvm-disk.sh)使用的是外部 macOS 的镜像工具，无法据此断言访客具备可用的磁盘管理服务、权限或同样的输出字段。使用替身只能验证检查逻辑。
- 原盘和候选盘的整盘大小不同，能排除未扩容原盘。GPT 和卷身份保留，需要宿主凭证才能识别相同尺寸、相同 UUID 的其它克隆。现有访客没有可查询本次宿主路径、inode 和激活摘要的可靠接口。因此未提供自动写入，未手工修改 APFS 元数据。尚需验证停机冷复制、实际维护选择和恢复、Apple 原生工具的能力、恢复分区可用性、重新检查文档内容及重启持久性。参见[迁移前的检查项](REC-RESIZE.md)。

## 本次离线证据

```sh
umask 077
mkdir -p out/rec-grow-1228
TMPDIR="$PWD/out/rec-grow-1228" nice -n 19 python3 -IB tests/test_rec_grow.py -v
```

[14 项离线用例](../tests/test_rec_grow.py)使用 201 KiB 合成盘和模拟的 Apple 命令。回读与预期字节一致，`sgdisk --verify` 通过。用例覆盖空间不足、写入和同步失败、读回损坏、文件冲突、摘要不符、独立副本及容量核对、访客读数不匹配和拒绝写入。历史 B13 配对测试留在本地提交 `371ba5b` 中。
