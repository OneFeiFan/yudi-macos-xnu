# 从零生成 xnulinux 用的 macOS 27 系统盘 —— 完整步骤

> 产物：`disk-boot.raw`（50,000,000,000 字节 / 46.57 GiB）
> 来源镜像：`ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2`（macOS 27.2，build 26B123）
> 全程 Linux（WSL2 可用），**不需要苹果设备**
> 关键数字先记住：**65 个 512 MiB 层 + 1 个 152.1 MiB 末层 → ASIF 35,056,099,328 字节 → raw 50,000,000,000 字节**

---

## 0. 前置条件

| 项 | 要求 |
|---|---|
| 系统 | Linux（Ubuntu 24.04 实测）/ WSL2 |
| 磁盘 | ≥ 150 GB 空闲（层 30 + asif 33 + raw 47 + boot 47） |
| 工具 | `curl jq oras lz4 gcc python3 7z sgdisk losetup` |
| 权限 | `losetup` / `mount` 需要 root；APFS 读写需要 **apfs.ko**（Linux 内核模块，见第 8 步） |
| 时间 | 下载 29.9 GB（视带宽）+ 解码 2 分钟 + 转换 10–15 分钟 + 盘准备 10 分钟 |

工作目录用 `$HOME/macos27-work`（各脚本的默认值）；下文出现的 `/path/to/yudi-workspace/tart-work` 是作者当时的路径，可自行替换。

---

## 1. 取 manifest，落层清单

```bash
export PATH=$HOME/bin:$PATH          # oras 放在 ~/bin
W=/path/to/yudi-workspace/tart-work; mkdir -p $W/layers; cd $W

REPO=cirruslabs/macos-golden-gate-vanilla
oras manifest fetch ghcr.io/$REPO:27.2 --format json > manifest.raw.json
jq '.content // .' manifest.raw.json > manifest.json

# 66 个 disk 层的 idx / size / digest
jq -r '.layers | to_entries[]
       | select(.value.mediaType|test("disk"))
       | "\(.key) \(.value.size) \(.value.digest)"' manifest.json > disk-layers.tsv
wc -l disk-layers.tsv      # 必须是 66
```

**要点**
- oras 1.4 的 `--format json` 输出是「descriptor + content」包一层，真正的 manifest 在 `.content` 里，必须 `jq '.content // .'` 剥出来。
- mediaType：`application/vnd.cirruslabs.tart.config.v1` / `.disk.v2` / `.nvram.v1`。**只取 `disk`**。
- 每层还带两个 annotation，后面校验要用：
  - `org.cirruslabs.tart.uncompressed-size`（通常 536870912）
  - `org.cirruslabs.tart.uncompressed-content-digest`（解压后内容的 sha256）

---

## 2. 下载 66 层（可续传 + 校验）

镜像源两条路，**任选一条**：

**A. 直连 GHCR（可靠，但受网络影响）**

```bash
# token 缓存 + curl Range 续传；单层 ~400 MB
P=6 ./scripts/01-fetch.sh
```

**B. Windows 侧 oras.exe（实测单流 2.87 MB/s，最稳）**

```powershell
.\scripts\01-fetch.ps1 -Throttle 4        # 需要 PowerShell 7+ 与 oras.exe
```

**校验（必做）**

```bash
python3 lib/check_layers.py        # 层数 + 文件大小
python3 lib/check_layer_hashes.py  # 每层 sha256 对 manifest
```

> 反面教材：**不要**用 docker.1ms.run / 1panel.live / ixdev.cn / hub.rat.dev / xuanyuan.me
> ——它们只代理 Docker Hub，且 blob CDN 有 Cloudflare JS 挑战（403）；
> ghcr.nju.edu.cn 能出 manifest 但 blob 挂死（0 字节）。

---

## 3. 编译 bv41 解码器

层的格式**不是 LZ4 frame**，是苹果 Compression.framework 的私有容器：

```
"bv41" | u32 LE 解压后大小 | u32 LE 压缩后大小 | LZ4 raw block
"bv4-" | u32 LE 解压后大小 | 原样数据        ← 注意：没有压缩长度字段
"bv4$"                                    ← 结束
```

- LZ4 block 允许引用**前一块**的输出 → 必须 `LZ4_decompress_safe_usingDict`，dict = 前 64 KiB
- 用系统自带 liblz4 就够，不需要头文件：

```bash
gcc -O2 -o bv41 bin/bv41.c /usr/lib/x86_64-linux-gnu/liblz4.so.1
./bv41 layers/01.bin /tmp/01.raw && ls -l /tmp/01.raw   # 必须是 536870912
```

**自查**：前 65 层必须正好 512 MiB，最后一层必须是 159,490,048 字节（152.1 MiB）；最后能读到 `bv4$`。读不到 = 解码器错了。

---

## 4. 逐层解码并拼接成 ASIF

```bash
: > asif.img
for i in $(seq -w 1 66); do
  ./bv41 layers/$i.bin part.raw
  cat part.raw >> asif.img
  rm -f part.raw
done
stat -c%s asif.img      # 必须是 35056099328
```

**校验（这一步能直接发现层序错乱）**

```bash
python3 lib/check_asif.py
# 期望输出：checked=66 bad=0 end_offset=35056099328
```

它做的事：按 manifest 顺序，把 `asif.img` 按每层 `uncompressed-size` 切片，
分别算 sha256，和该层 annotation 里的 `uncompressed-content-digest` 比对。
**只要有一层对不上，就是层序或解码错了，不要往下走。**

> ASIF 的小知识：文件头是 `shdw`，chunk = 1 MiB，block = 512B，
> 头部/目录/表大约占前 13 MiB，虚拟盘 50,000,000,000 字节，
> guid = `1305fe22-1ba7-4eca-baa8-326c577ffbfc`。
> 头之后第一块数据正好落在 13 MiB，所以 offset 13 MiB + 512 处能看到 `EFI PART`——这是最快的 sanity check。

---

## 5. ASIF → raw（**这里就是当初的坑**）

用 `dissect.hypervisor`（`pip install --user dissect.hypervisor`）读 ASIF，但**必须按虚拟盘大小补零**：

```python
# asif2raw.py（修正版）
import sys, time
from dissect.hypervisor.disk.asif import ASIF

src, dst = sys.argv[1], sys.argv[2]
img = ASIF(open(src, "rb"))
print("virtual disk :", img.size, "chunk:", img.chunk_size, "block:", img.block_size)

total = 0
t0 = time.time()
with img.open() as r, open(dst, "wb") as w:
    while total < img.size:
        n = min(16 << 20, img.size - total)
        buf = r.read(n)
        if not buf:                      # ← 未分配/零块：补零，绝不能 break
            buf = b"\0" * n
        w.write(buf)
        total += len(buf)
        if total % (1 << 30) < (16 << 20):
            print(f"  {total/2**30:6.2f} GiB  {total/(time.time()-t0)/2**20:6.1f} MiB/s", flush=True)

assert total == img.size, (total, img.size)   # ← 这一行能省掉一整晚返工
print("done:", total, "bytes")
```

```bash
python3 bin/asif2raw.py asif.img disk.raw
stat -c%s disk.raw      # 必须是 50000000000，不是 49999057920
```

**当初错在哪**：`while True: buf = read(); if not buf: break` —— ASIF 末尾是未分配区，
`read()` 直接返回空，循环提前退出，**少写 942,080 字节（1,840 个扇区 / 920 KiB）**，
而磁盘最末尾的 33 个扇区正是 **备份 GPT 头 + 分区表项**。
结果：主 GPT 说盘有 50 GB、备份 GPT 不存在 → 分区表不自洽，`gdisk`/`parted` 报
*backup GPT not at end of disk*，读备份表校验的挂载/引导路径直接失败。
从头 46.5 GB 一个字节都没错，错的只有尾巴。

**事后补救**（如果已经生成了短文件）：

```bash
truncate -s 50000000000 disk.raw   # 补零到虚拟盘大小
sgdisk -e disk.raw                 # 把备份 GPT 挪到真正的盘尾并重建
sgdisk -v disk.raw                 # 应输出 "No problems found"
```

---

## 6. GPT 与内容验证

```bash
fdisk -l disk.raw
# 期望：
#   50,000,000,000 bytes, 97656250 sectors
#   part0 iBootSystemContainer  500 MiB   @40
#   part1 Container           42064 MiB   @1024040
#   part2 RecoveryOSContainer  5120 MiB   @87170528
```

> `fdisk` 的显示会四舍五入成 42064 / 5120 MiB；精确值是 42,063.71 / 5,119.96 MiB（86,146,488 / 10,485,688 扇区）。

主/备 GPT 都要在：

```bash
dd if=disk.raw bs=512 skip=512       count=1 2>/dev/null | head -c8   # EFI PART
dd if=disk.raw bs=512 skip=97656249  count=1 2>/dev/null | head -c8   # EFI PART（备份）
```

再看一眼 APFS 容器（只读，不需要 rw）：

```bash
LOS=$(losetup --find --show --read-only --offset 524308480 --sizelimit 44107001856 disk.raw)
mount -t apfs -o ro,vol=0 "$LOS" /mnt/sys && ls /mnt/sys/System/Library | head && umount /mnt/sys
mount -t apfs -o ro,vol=4 "$LOS" /mnt/data && cat /mnt/data/System/Library/CoreServices/SystemVersion.plist && umount /mnt/data
losetup -d "$LOS"
```

> 偏移是算出来的：`1024040 × 512 = 524,308,480`，`42064 MiB = 44,107,001,856`。
> 卷序号：**vol=0 System / vol=1 Preboot / vol=4 Data**。

---

## 7. 记录版本信息（交付时需要）

```
ProductVersion : 27.2
ProductBuildVersion : 26B123
```

若要 kernel collection：`/System/Library/KernelCollections/`（Apple Silicon 运行时实际用的是
Preboot 卷上 `Preboot/<uuid>/boot/System/Library/KernelCollections/`）。

---

## 8. 盘准备（让 XNU 能跑起来，不是拼装的一部分但必需）

### 8.1 准备 apfs.ko

Linux 默认没有可写的 APFS 驱动。需要 apfs 内核模块（rw 支持），`insmod apfs.ko` 后再挂载。

### 8.2 展开 Preboot 里的 cryptex（rsync）

```bash
# 从 Preboot 卷的 cryptex1/current/{os,app}.dmg 展开成目录
mount -t apfs -o ro "$LOOP_OSDMG"  /mnt/src-os
mount -t apfs -o ro "$LOOP_APPDMG" /mnt/src-app
mount -t apfs -o readwrite,vol=1   "$LOOP_DISK" /mnt/preboot

rsync -aH --numeric-ids --sparse /mnt/src-os/  /mnt/preboot/Cryptexes/OS/
rsync -aH --numeric-ids --sparse /mnt/src-app/ /mnt/preboot/Cryptexes/App/
sync
```

**验收**（当时日志里的真实数字）：

```
Preboot 卷: 42G，使用从 31G → 38G
Cryptexes/OS 文件数 : 6672
Cryptexes/App 文件数: 2664
dyld_shared_cache_arm64e* 系列大小合计约 7 GB
```

### 8.3 写 Data 卷（vol=4，可写）

| 写入物 | 目的 |
|---|---|
| `Library/LaunchDaemons/xnulinux.shell.plist` | 开机拉一个 root shell 到 `/dev/console`，方便调试 |
| `Library/LaunchDaemons/xnulinux.awake.plist` | `pmset -a displaysleep 0 sleep 0 disksleep 0` |
| `Library/LaunchAgents/xnulinux.nosaver.plist` | 关屏保 |
| `private/var/db/com.apple.xpc.launchd/disabled.plist` | 禁用 watchdogd / iomfb_bics_daemon / audiomxd / coreaudiod / PerfPowerServices / oahd 等 |
| `private/etc/sysctl.conf` | `kern.memorystatus_highwater_enabled=0` |
| `Library/Preferences/com.apple.keyboardtype.plist` | 预置键盘类型，跳过首启向导 |

权限统一 `chown 0:0`、`chmod 644`。

---

## 9. 交付物清单

| 文件 | 大小 | 用途 |
|---|---|---|
| `asif.img` | 35,056,099,328 | 中间产物，可删 |
| `disk.raw` | 50,000,000,000 | 干净的安装器盘（GPT 完整） |
| **`disk-boot.raw`** | 50,000,000,000 | **最终交付：盘准备后的可启动盘** |
| `layers/01..66.bin` | ≈30 GB | 可删（除非要重做） |

> `disk-boot.raw` 的 sha256 只用于核对这一份产物；重建后 APFS 元数据/时间戳不同，不保证字节一致。

建议同时固化：

```bash
sha256sum disk-boot.raw > disk-boot.raw.sha256
sgdisk -v disk-boot.raw        # No problems found
```

---

## 10. 踩过的坑（按重要性）

1. **永远断言字节数**：`assert total == img.size`。少写 920 KiB 尾巴 = 备份 GPT 没了，症状却是“盘看着能用、一切校验都怪”。
2. **层不是 LZ4 frame**：`lz4 -d` 会直接报 `Unrecognized header`。`bv4-` 块**没有**压缩长度字段，格式猜错会从第一个原样块开始错位。
3. **manifest 要剥 `.content`**：oras 1.4 输出是包装过的 JSON。
4. **只有 66 个 disk 层**：config（499 B）和 nvram（32 MiB）不参与拼盘。
5. **前 65 层必须正好 512 MiB，末层必须是 159,490,048 字节**，否则就是解码器/字典窗口的问题。
6. **拼完必须做 per-layer digest 校验**（`lib/check_asif.py`），它能区分“层序错”和“解码错”。
7. **APFS 偏移别手算错**：容器 = `LBA × 512`，`vol=0/1/4` 分别是 System/Preboot/Data。
8. **`cat` 顺序 = manifest 顺序**，不要按文件名排序以外的方式重排。
9. 国内 Docker 镜像对 GHCR **无效**，别再浪费流量做探测。

---

## 11. 一键脚本索引（都在本目录）

| 脚本 | 作用 |
|---|---|
| `scripts/01-fetch.sh` | WSL：GHCR + token 缓存 + 续传 |
| `scripts/01-fetch.ps1` | Windows：oras 并行下载（PowerShell 7+） |
| `bin/bv41.c` | 层解码器 |
| `scripts/02-assemble.sh` | 66 层 → `asif.img` |
| `bin/asif2raw.py` | ASIF → raw（**必须用修正版**） |
| `lib/check_layers.py` / `lib/check_layer_hashes.py` / `lib/check_asif.py` | 三级校验 |
| `scripts/05-preboot.sh` | 展开 cryptex 到 Preboot |
| `scripts/disk-prep.py` + `scripts/disk-prep.sh` | 写 Data 卷的守护进程/plist |
