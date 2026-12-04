# macOS 27 系统盘构建工具链

从公开的 tart OCI 镜像，在**没有苹果设备**的 Linux/WSL2 上，一步步生成 xnulinux 能用的
macOS 27.2 系统盘（raw，50,000,000,000 字节）。

- 镜像源：`ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2`（build 26B123）
- 关键锚点固定：层摘要、ASIF/raw 字节数都有校验；`disk-boot.raw` 经 APFS 写入，重建后哈希不保证一致
- 关键修复：ASIF → raw 时按虚拟盘大小补零（否则会丢磁盘末尾 942,080 字节，备份 GPT 随之丢失）

## 目录

```
bin/bv41.c            Apple bv41 层解码器（C，链 liblz4）
bin/asif2raw.py       ASIF → raw（带 size 断言）
scripts/01-fetch.sh   WSL/Linux：GHCR 下载（token 共享 + 续传 + 逐层校验）
scripts/01-fetch.ps1  Windows：oras.exe 下载（PowerShell 7+）
scripts/02-assemble.sh 66 层 → asif.img，并做逐层 digest 校验
scripts/03-asif2raw.sh ASIF → disk.raw，确保备份 GPT 在盘尾
scripts/04-verify.sh  校验 raw 盘（GPT/分区/APFS 偏移）
scripts/05-preboot.sh 展开 Preboot 里的 cryptex（OS / App）
scripts/disk-prep.py  写 Data 卷（LaunchDaemons / 禁用守护进程 / sysctl）
lib/check_*.py        三级校验
data/layers.tsv       66 层的 idx / size / digest（这是复现的锚点）
data/manifest.json    完整 manifest（含每层 uncompressed digest）
data/expected.env     产物大小与 SHA256 记录
verify.sh             端到端校验
docs/RUNBOOK.md       详细步骤与踩坑
```

## 依赖

```bash
sudo apt install -y curl jq lz4 gcc python3 p7zip-full gdisk
pip install --user dissect.hypervisor
# oras（无需 root）
curl -sSL https://github.com/oras-project/oras/releases/download/v1.4.0/oras_1.4.0_linux_amd64.tar.gz \
  | tar xz -C ~/bin
```

APFS 读写还需要 `apfs.ko`（内核模块），只读校验可先跳过。

`scripts/01-fetch.ps1` 需要 PowerShell 7+ 与 `oras.exe`；`scripts/01-fetch.sh` 只需要 `curl`/`python3`。

## 快速开始

```bash
export WORK=$HOME/macos27-work
mkdir -p $WORK

# 1) 下载 66 层（约 29.9 GB / 27.9 GiB）
P=6 ./scripts/01-fetch.sh

# 2) 拼出 ASIF（33 GiB）
./scripts/02-assemble.sh

# 3) 转成 raw（50 GB）
./scripts/03-asif2raw.sh

# 4) 校验
./scripts/04-verify.sh
./verify.sh --fast
```

## 期望数字（复现的硬标准）

| 阶段 | 文件 | 字节数 | 其它校验 |
|---|---|---|---|
| 下载 | `layers/01..66.bin` | 29,930,705,251（合计，压缩） | 每层 sha256 == manifest |
| 拼装 | `asif.img` | **35,056,099,328** | 逐层 `uncompressed-content-digest` 全对 |
| 转换 | `disk.raw` | **50,000,000,000** | 主 GPT @512、备份 GPT @LBA 97656249 |
| 准备 | `disk-boot.raw` | 50,000,000,000 | Preboot/Cryptexes 文件数 6672 / 2664 |

分区（偏移写死在 `04-verify.sh`）：

| # | 名称 | 大小 | 起始 LBA | 字节偏移 |
|---|---|---|---|---|
| 0 | iBootSystemContainer | 500 MiB | 40 | 20,480 |
| 1 | Container (APFS) | 42064 MiB | 1024040 | **524,308,480** |
| 2 | RecoveryOSContainer | 5120 MiB | 87170528 | 44,631,310,336 |

> 表中 42064 / 5120 是四舍五入显示；`04-verify.sh` 按精确扇区数 86,146,488 / 10,485,688 校验。

APFS 卷序号：`vol=0` System / `vol=1` Preboot / `vol=4` Data。

## 校验

```bash
./verify.sh            # 全量，含 50 GB ×2 的 sha256（约 5–8 分钟）
./verify.sh --fast     # 只查大小 + GPT + 逐层 digest
```

成功输出 `ALL_CHECKS_PASS`。

> `asif.img` / `disk.raw` 是确定性变换，哈希可当字节级复现基准；`disk-boot.raw` 经过 rsync + APFS 写入，重建后不保证字节一致，`BOOT_SHA256` 只用于核对这一份产物。

## 三个最容易踩的坑

1. **ASIF 转 raw 丢了尾巴**
   `read()` 遇到未分配区返回空，如果 `break` 就会少写 942,080 字节（1,840 扇区），
   正好是备份 GPT。症状：盘“看着能用”，但 `gdisk`/`parted` 报
   *backup GPT not at end of disk*。
   救法：`truncate -s 50000000000 disk.raw && sgdisk -e disk.raw`。

2. **把层当 LZ4 frame 解**
   格式是 `bv41` 私有容器；`bv4-` 原样块**只有**解压后大小，没有压缩长度。
   猜错会从第一个原样块开始错位，解出来的字节数不对。

3. **oras 的 manifest 包了一层**
   `oras manifest fetch --format json` 输出是 descriptor + `.content`，
   直接读 `.layers` 会得到 null。

## 一遍过的话大概多久

下载 29.9 GB（看带宽）+ 解码 2 分钟 + 转换 10–15 分钟 + 盘准备 10 分钟。

## 许可

本目录的脚本与文档为本项目原创，MIT（见仓库顶层 README）。
`data/manifest.json`、`data/layers.tsv` 是 Cirrus Labs 镜像的元数据；镜像本身不随本仓库分发。

## 来源与合规

- 镜像：ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2（Cirrus Labs 用苹果安装器构建的 VM 镜像）
- 本工具链**不包含任何苹果二进制**，只包含脚本、清单与本项目反推的格式说明
- 生成出来的 disk.raw / disk-boot.raw 是苹果的操作系统镜像：**只可用于自己研究，不要分发**
- Apple EULA 只允许 macOS 跑在苹果硬件上；可复现 ≠ 可分发
