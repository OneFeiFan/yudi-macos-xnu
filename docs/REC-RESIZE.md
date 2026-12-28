# 独立模式工作盘容量分析

本次 macOS 用户卷剩余 **2.504 GiB**，同轮 REC 启动前的宿主分区剩余 **388.598 GiB**。这两个数字来自不同时间点。平板存储仍有空间，文件保存受访客用户卷限制。仅给镜像文件加长不会使 macOS 多出可用空间。

本页和[分析工具](../tools/boot-menu/storage/resize/inspect_image.py)只支持本批 yudi 布局的只读判断。没有可直接部署的扩容器。未改工作盘、冷备、Android 分区、内核或安装器。

## 确认过的布局

离线读取冷备的保护 MBR、主副 GPT、三个分区的 APFS 容器检查点和主容器卷映射。该文件长 50,000,000,000 字节，含 97,656,250 个 512 字节扇区。下面的位置来自冷备。结合同一轮内核 `XnuDisk` 和 `dev_init` 记录，核对了工作盘总容量和三个分区对应的块数。还核对了同一合成 APFS 设备上的 System、Preboot、Data 三个卷 UUID。工具只报告是否匹配，不打印标识符。

| GPT 项 | 首尾 LBA，均含 | 容量，字节 | 访客 4096 字节块数 |
| --- | --- | ---: | ---: |
| 1 Apple_APFS_ISC | 40–1,024,039 | 524,288,000 | 128,000 |
| 2 Apple_APFS | 1,024,040–87,170,527 | 44,107,001,856 | 10,768,311 |
| 3 Apple_APFS_Recovery | 87,170,528–97,656,215 | 5,368,672,256 | 1,310,711 |

三个容器各自已占满对应分区范围。这里描述的是容器边界，未表示容器内文件已占满。主容器和恢复分区之间没有空隙，恢复分区后仅剩一个可用扇区，随后是备用条目表和 GPT 头。Data 的 `df -k` 记录中总容量 43,073,244 KiB，可用 2,625,224 KiB。APFS 在多个卷之间共享容量，不能按 Data 文件用量反推空闲或认定旧暂存能释放多少。保留原件，避免大文件导入，参见[只读空间检查](REC-GUEST-SPACE.md)。

**适用边界**　冷备与工作盘的尺寸、分区容量和卷身份一致，可以用于本次布局分析。现有日志没有给出工作盘两份 GPT 的完整字节或当前分区起止 LBA，也无法证明冷备包含后续的文档。实际变更前应重新核对停机后的最新工作盘，保留整盘和对应 `.yudi` 状态目录。不得拿历史冷备直接覆盖。

## 只读重现

在 Linux 主仓中用 Python 3.10 或更高版本。只读工具使用 `O_NOATIME`，需要拥有这些离线文件的普通账户。遇到权限不足不自动回退。只接受普通文件，拒绝最终路径为链接的输入。此命令只读本机已有恢复材料与定向记录，不下载、不挂载、不访问平板。

```sh
python3 -IB tools/boot-menu/storage/resize/inspect_image.py \
  private/repro-1212/restore/mac.img \
  --session private/independent-1227/fki-extents-1228 \
  --add-mib 8192 --reserve-mib 4096
```

- `--session` 下的 `select.log` 提供启动预检读数，`started/*.kernel.log` 须恰好一份，`readback.log` 取精确挂载在 `/System/Volumes/Data` 的可用量。缺失、冲突、非预期格式均不作肯定判断。省略会话参数时仍可读取几何，不给出候选布局。
- 只支持本次 512 B 扇区、128 项 GPT、三分区顺序、4 KiB 容器块以及[原有卷映射](../tools/disk_layout.py)子集。检查头和条目 CRC、主副一致、分区唯一与不重叠、APFS 元数据校验和卷组配对。读取前后核对文件身份、长度和时间。未检查每一块用户内容、所有 APFS 树或快照。
- 返回 0 表示历史样本满足几何估算条件，1 表示缺条件或不匹配，2 表示输入不可读或格式异常。`write_authorized` 恒为假，`future_data_available_kib` 恒为空。工具不写任何镜像。
- 示例增量 8 GiB，预留 4 GiB 是演示参数，可调整。另建完整工作副本的逻辑容量 58,589,934,592 字节，即 54.566 GiB。按历史宿主余量，扣除该副本、预检已知开销和示例预留后约剩 330.032 GiB。不将稀疏区或保留原盘算成可释放空间。额外备份、暂存、配额、实时变化和元数据开销仍须核对。
- 对这份输入，若单独构造副本并将恢复分区整体后移 8 GiB，预计其范围为 LBA 103,947,744–114,433,431，备用 GPT 头为 LBA 114,433,465。此时主容器仍是 44,107,001,856 字节。新连续空隙是 8 GiB，主分区的理论上限为 52,696,936,448 字节。上述数值不能照抄用于设备操作。

## 空白样盘验证

[用例](../tests/test_rec_resize.py)只生成固定大小的合成数据，使用已有 `test_disk_layout.py` 的简化卷元数据。没有接收镜像路径的写入接口。原样盘 201 KiB，新样盘 1,225 KiB。需要本机的 `sgdisk`，本批版本为 1.0.8。

```sh
mkdir -p out/rec-size-1228
TMPDIR="$PWD/out/rec-size-1228" python3 -IB tests/test_rec_resize.py -v
```

| 验证 | 结果 |
| --- | --- |
| 单纯延长 raw，保护 MBR 和 GPT 仍指向旧盘尾 | 拒绝 |
| 只把备用 GPT 移到新盘尾 | `sgdisk --verify` 通过，新增空间仍在 Recovery 后面 |
| 在新空白文件里重放 GPT，后移恢复分区并复制其合成字节 | 两套 GPT 均通过独立校验，三个分区内容逐字节一致，卷组不变。主分区后出现 1 MiB 连续空隙，APFS 容量不变 |
| 再扩大 GPT 第 2 项但保持 NXSB 原值 | GPT 通过，发现 1 MiB 未被容器使用，拒绝当作已扩容 |
| 备用 GPT 损坏、分区重叠、Recovery 容器元数据损坏、链接、错误挂载、分区或卷身份冲突、完整候选盘空间不足 | 拒绝或不给出布局 |

合计 11 个独立用例。`out/rec-size-1228/geometry.log` 记录初始 10 项，增加实机记录比对后 `identity.log` 和 `identity-samples.log` 记录新增和受影响的 6 项。最终真实布局输出为 `verified.json`。临时样盘已自动移除。小样盘仅验证 GPT 和少量合成 APFS 元数据，无法挂载为完整 APFS 卷。

## 下一次实际扩容还需要什么

1. 正常停机后建立最新工作盘及配套状态的可恢复副本。核对当前两份 GPT、扇区尺寸、卷组、实际使用量和真实可用空间。原盘应保留并保持离线，避免两份相同卷 UUID 同时被系统发现。[XnuDisk](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp) 在启动时读取区块数，媒体状态报告没有变化，不适合在线改变后端文件大小。
2. 先在完整可丢弃副本上验证恢复分区能否迁移，保留 ISC、主分区原内容、各 GUID、属性和恢复分区内容。为恢复分区腾位置时优先从源写入独立新目标，避免在同一路径内重叠搬移。核对每个分区内容、主副表和启动恢复能力。样盘结果未证明 Apple 恢复流程允许移动其起始地址。
3. 在具有 Apple 原生 APFS 工具的维护环境，对副本确认卷组、物理存储区、可扩展范围及恢复支持。先只查询 `diskutil apfs list` 与 `resizeContainer` 的 `limits`。如果不支持该布局或不能验证恢复功能，停止并保留原盘。本机 WSL 没有对应工具。后续应由原生工具管理 GPT 和容器扩展，禁止手工改 NXSB、删除恢复分区或把 GPT 可用空间当作文件系统余量。
4. 扩展后核验分区、APFS、恢复能力和最终 Data 余量。新文件换了 inode 和长度，[绑定逻辑](../tools/device-launch/bind-candidate.py)和[启动预检](../tools/device-launch/boot-probe.sh)要求重新生成配套。用可抛弃文件验证落盘、同步、重启后重开，再决定是否切换。若失败，切回保留的原盘、状态与启动配套。以上真实迁移和开机步骤均未执行。

## 已完成扩容的副本怎样接入 REC

下节适用于未来已经通过 Apple 原生工具扩容、停机核验完成的独立副本。这里开发的是离线配对和选择候选。没有运行真实扩容、写入平板、切换实盘或修改标准安装包。

| 入口 | 盘长与身份的约束 |
| --- | --- |
| [xnu.ko](../source/xnulinux/xnu-ko/xnu_main.c#L1973) 和 [XnuDisk](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp#L81) | 模块打开可写工作盘时取得 `fki_u64 dk_size`，经 `LINUX64_CALL_DISK_SIZE` 返回。XnuDisk 启动时按扇区大小计算块数。本实现没有 50 GB 常量。已启动的媒体不会自动发现新长度。只读 `hostdisk` 是安装载荷，不能作为扩容目标。 |
| [安装器](../tools/installer/yudi.py#L551) 与 [绑定器](../tools/device-launch/bind-candidate.py#L101) | 新安装按实际字节数检查宿主余量，上传校验整盘 SHA-256。绑定器要求正 inode、正长度、512 字节对齐、有效卷 UUID 和受支持路径。`boot-probe.sh` 还要求常规文件、硬链接数 1、正确 inode 和长度，拒绝与保护盘同一个文件。 |
| [离线复用](../tools/boot-menu/rec-local.py#L159) | `--rec-state` 和 `--rec-local` 都会锁定旧身份，禁止混入新路径或 UUID。不能改旧会话的 `session.json`。新候选使用显式参数重新装配。 |
| [普通更新](../tools/installer/update-slot.sh#L41) 与 [选择恢复](../tools/installer/select-kit.sh#L96) | 更新器只允许同一盘。REC 原选择器会比较两个 `WORK-DISK` 文件，副本路径不同会在选择和恢复时都报 `YUDI_REC_SELECTION_CONFLICT WORK-DISK`。该保护继续保持。 |

### 配对前的输入

- 保留当前正在用的原始启动包、配套恢复镜像和状态目录。原盘、扩容盘必须分别使用 `/data/local/tmp/yudi-kit-<20 位小写十六进制>/work.img`，两者 inode 不同。两个工作目录和各自的 `work.img.yudi` 应为 root 专用 0700。盘和状态中的 `keystore.bin` 应为 0600、单硬链接、普通文件。新旧密钥文件应各自独立、内容相同、长度 1 MiB。不要把运行中的控制文件当成可复用状态。
- 沿用[八核配套命令](REC-STORAGE-FIRST.md#八核测试恢复镜像与实际启动包)的相同安装器、客体、桥、CPU 配置、恢复镜像与桌面参数。新输出目录须为空闲路径。去掉 `--rec-state` 或 `--rec-local`，用 `--disk "$new_device_path" --disk-inode "$new_device_inode" --disk-bytes "$new_device_bytes" --disk-image "$new_local_raw" --consumer "$same_consumer"`。路径、inode 和长度来自**已校验的平板副本**，不能填电脑端 inode。原 `preboot_uuid` 若与卷组 UUID 不同则本候选不支持。配对器只接受同一组已核对的标准启动参数。
- 当前方案需要取得与平板两份已停机文件逐字节匹配的离线原始镜像。旧冷备或相同 UUID 无法代替当前工作盘的完整冷副本。没有合格输入时止于前面的只读分析。不要在副本尚未通过 APFS、恢复分区、文件抽样重开和一致性检查时执行切换。

### 独立配对接口

[生成器](../tools/boot-menu/storage/resize/pair.py)先分别运行已有的 `rec-local.check_pair`，核对同一个恢复镜像和两个完整 prepared 目录。它检查归档、启动器、运行件清单，除工作盘路径、身份及其校验值外，其它文件和启动参数必须一致。原、新两份镜像均按只读方式顺序散列一次，可能耗时较长。只需手工核对尺寸时使用上面的 `inspect_image.py`。不要把输出脚本、启动包或私有路径放进公开仓库。

```sh
umask 077
mkdir -p out/rec-size-1228
python3 -IB tools/boot-menu/storage/resize/pair.py \
  --installer out/rec-storage-first-image/installer --image "$same_recovery_dir" \
  --old-kit "$previous_prepared" --new-kit "$candidate_prepared" \
  --old-raw "$old_cold_copy" --new-raw "$expanded_cold_copy" \
  --output "$PWD/out/rec-size-1228/choose-private.sh"
```

- 要求两个镜像 GPT 标识、分区类型与标识、属性和标签一致，主分区起点不变，新增空间为整 MiB，主容器与主分区同步扩展相同字节数，Recovery 后移相同字节数。逐字节核对 ISC 和 Recovery 的摘要，核对 APFS 容器与卷身份。即使拥有合格几何，本工具也不能验证主容器内用户内容完整。
- [切换条件](../tools/boot-menu/storage/resize/gate.sh.in)叠加到固定摘要的选择器，保留解密、停机、原选择锁、待执行任务冲突、发布前保存回退槽和原子更新 `active.conf` 等条件。只接受 `select-resized NEW_LAUNCHER_SHA OLD_LAUNCHER_SHA` 或 `restore-original NEW_LAUNCHER_SHA OLD_LAUNCHER_SHA`，两个参数均为完整启动器摘要，顺序固定。生成脚本只能在对方配置完全匹配的这一对 REC 包之间使用。它没有上传、自动运行、关机或删除工作盘功能。
- 选入前要求两份运行件都能通过同一 REC 环境预检，两个盘的路径、身份、完整内容和独立密钥副本相符。持有选择锁期间会全量读取两盘。真实设备还要核对执行时长、电量和可中断性，不能直接接入有短超时的 UI。
- 恢复只重新散列原盘，要求原盘仍与停机副本相同，并保留两份发布目录。候选盘已经写过、损坏或密钥丢失不会阻断此条退路。原盘密钥检查只核对文件属性，必须另留可信的完整状态备份。中断发生在原配置发布后时，可再次核对同一对状态收尾。回退不合并副本中的新文档，也不会清理副本。更换回原盘后，本次专用脚本不能继续作为日常更新器。
- 原版橙狐“恢复”仍执行标准的同盘检查。独立候选未写进当前橙狐菜单或安装器。实际切换前需先准备停止状态下能够再次调用的同一份专用脚本并核对摘要，确认能取得完整的原包、状态和恢复镜像。两份盘不应同时挂到同一访客中。

### 本轮验证范围

`out/rec-size-1228/kit.log` 记录对 `ee622f63c85f22ac` 的真实预备包只读解析。盘长 50,000,000,000 字节，除 `WORK-DISK` 和 `boot-probe.sh` 两项单独核对外，保留 78 项固定运行文件。没有对整份真实盘做散列、复制、修改或选择。

```sh
mkdir -p out/rec-size-1228
TMPDIR="$PWD/out/rec-size-1228" python3 -IB tests/test_rec_resize_pair.py -v
```

[8 项回放](../tests/test_rec_resize_pair.py)结果在 `out/rec-size-1228/switch-final.log`。小样盘只在内存中构造预期容量的合成 NXSB 样本，不能用来调整真实 APFS。临时本地套件经过归档解析、启动文件校验、投影选择器和 `magisk/launch.sh --check`；属性和路径由普通用户夹具模拟。验证了默认同盘限制、明确切换、候选损坏后的原盘恢复、发布中断续办、旧配置混入、硬件忙、密钥不符、原盘被改、恢复分区字节变化和仅扩大 GPT 时的拒绝。真实两套镜像共同 `check_pair`、实际 Android 文件属性、物理掉电持久性和 APFS 扩容仍待合格输入后验证。

主仓默认的 `rec-local.py` 会按六件首取包检查，遇到八件配套拒绝是预期行为（`source-check.log`）。上例显式传 `--installer`，绑定 `SHA256SUMS` 为 `1d4d50f3…` 的八件安装器。经主仓验证器核对整个安装器后才使用其对应的 `check_pair`。对 `ee622f63c85f22ac` 原包和实际恢复镜像检查通过，覆盖 80 个运行文件和 18 个 ramdisk 配对项，记录见 `paired-check.log`。六件版本省略该选项。不会在检查失败后自动改用另一版本。另有 1 项专门拒绝未知安装器的用例，记录见 `switch-kit.log`。
