# 在电脑上制作 macOS 27.2 基础盘

[开发基线](CURRENT.md#26b123-开发基线)从 66 层原始输入制作基础盘，再展开 Preboot。已有正常安装回执的工作盘可直接使用[桌面包](../tools/gpu-native/launch/README.md#离线复现)，不需要重复制盘。

| 项目 | 说明 |
| --- | --- |
| 来源 | [Cirrus Labs 的 Tart 镜像](https://github.com/cirruslabs/macos-image-templates/pkgs/container/macos-golden-gate-vanilla) `ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2` |
| 下载 | 66 层，约 29.93 GB。工具按[锁定的来源和摘要](../vendor/macos27/NOTICE)逐层校验 |
| 电脑空间 | 同卷实测峰值约 115 GB，建议留 130 GB。WSL2 还要检查承载虚拟磁盘的 Windows 分区 |
| 输出 | `~/yudi-build/base-26B123/disk.raw`，约 50 GB |

> [!NOTE]
> 系统盘在本地制作，仓库不分发 macOS 镜像。[本轮实机记录](../tools/gpu-native/launch/README.md#独立盘冷启动)区分 66 层新盘和恢复盘副本。

## 1. 准备构建环境

组装在 Linux 或 WSL2 中运行。分层也可以先用 Windows 上的 Python 3.10 或更新版本下载。使用 `tools/assemble_image.py --download` 入口时安装 [ORAS](https://oras.land/docs/installation/)。以下以 Ubuntu 为例。

```sh
sudo apt update
sudo apt install git build-essential gdisk liblz4-dev python3-venv
# 在包含本轮开发基线的主仓根目录操作
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install dissect.hypervisor
```

## 2. 下载并校验

在仓库根目录用[分层下载器](../tools/fetch_macos_layers.py)下载。默认直接从 GHCR 获取公开镜像层。

```sh
build_dir="$HOME/yudi-build"
mkdir -p "$build_dir"
python3 -IB tools/fetch_macos_layers.py --inputs "$build_dir/cache" --jobs 5
```

直连慢时，在同一缓存改用 `--source nju`，对应[南京大学 GHCR 镜像](https://doc.nju.edu.cn/books/e1654/page/ghcr)。中断后重新运行会按 HTTP Range 继续已有的 `.part`。每层完成后先校验锁定尺寸和摘要，再生成 `.bin`。`Verified 66 public layers` 表示下载完成。若有一层摘要错误，移开日志指明的文件再重试。同一缓存只启动一个下载器，`--jobs` 指定并行层数。

Windows 下载时将 `--inputs` 设为缓存目录。组装时使用该目录的 WSL 路径，例如 Windows 的 `D:\yudi-cache` 在 WSL 为 `/mnt/d/yudi-cache`。

## 3. 生成基础盘并检查卷映射

在同一终端执行。输出目录应尚不存在。

```sh
python3 -IB tools/assemble_image.py \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
sha256sum "$build_dir/base-26B123/disk.raw"
```

看到 `Verified GPT/APFS base disk` 后保存摘要。此时基础盘的 GPT、APFS 对象映射、系统卷组和 Preboot UUID 已检查。ASIF 最后一个物理块可能映射到虚拟盘中段，转换器按逻辑块补齐短读，避免后续内容错位。

本轮 26B123 的 66 层重建得到 `c8b23c92e66a1c8dd2b991e1278ed697aa04b3992b89682c16825ac2b752d6fb`。该盘已有完整 GPT 和 APFS，Preboot 卷内的系统和应用文件还分别装在 `<卷组 UUID>/cryptex1/current/os.dmg` 与 `app.dmg` 中。`Cryptexes/OS` 和 `Cryptexes/App` 为空。

## 4. 在隔离虚拟机内展开 Preboot

只在首次制作 26B123 工作盘时运行。已准备好 Preboot 的盘直接进入[新盘首次安装](../tools/gpu-native/launch/README.md#从-66-层盘首次启动)。[制盘工具](../tools/prepare_preboot.py)只接收上面的基础盘，创建独立副本，在无网络的 QEMU 虚拟机里操作副本。给输出卷另留至少 51 GB，WSL2 同时检查 Windows 物理卷的可用空间。

复现环境为 x86_64 Linux、可用的 KVM、QEMU、静态 BusyBox、rsync、cpio、file、zstd、GCC 13 和 Python 3.10 或更新版本。准备以下 Ubuntu 24.04 内核包，版本均为 `6.8.0-163.163`。将四个 deb 放入单独的 `$build_dir/guest-debs`。这里的内核仅供制盘虚拟机使用。

- `linux-headers-6.8.0-163`
- `linux-headers-6.8.0-163-generic`
- `linux-image-unsigned-6.8.0-163-generic`
- `linux-modules-6.8.0-163-generic`

`DVM` 指向[同轮源码树](../tools/gpu-native/launch/README.md#离线复现)。只用其中的 APFS 计数修正补丁。以下命令在新的构建目录中运行，APFS 模块只由虚拟机加载。

```bash
set -euo pipefail
guest="$build_dir/preboot-linux"
mkdir "$guest"
for deb in "$build_dir"/guest-debs/*.deb; do dpkg-deb -x "$deb" "$guest"; done
rev=03187127cd2e62cf78321cdb942eb3a7b17981f9
src="$guest/linux-apfs-rw-$rev"
curl -fL "https://codeload.github.com/linux-apfs/linux-apfs-rw/tar.gz/$rev" -o "$guest/apfs.tar.gz"
echo "7bf4cbdb427697cfe4a2da72c20fe031cc19622c3b7dc47b9331a97f101162bf  $guest/apfs.tar.gz" | sha256sum -c -
tar -xzf "$guest/apfs.tar.gz" -C "$guest"
fix="${DVM:?}/patches/linux-apfs-rw/0001-user-data-block-counters.patch"
echo "ee27dd9df90a22920d68b1d94d90465978e4537100561fa0e7f2ff28c95774da  $fix" | sha256sum -c -
patch -d "$src" -p1 < "$fix"
(cd "$src" && ./genver.sh)
make -j12 -C "$guest/usr/src/linux-headers-6.8.0-163-generic" M="$src" modules
python3 -IB tools/prepare_preboot.py "$build_dir/base-26B123/disk.raw" \
  "$build_dir/prepared-26B123" --kernel-root "$guest" --apfs-module "$src/apfs.ko"
```

工具把两份 DMG 暂存到虚拟机内存，卸载只读 Preboot 后才对同一卷开启写入。写完后只读重挂，逐文件比对内容和符号链接。核对 `preboot.log` 中的 `PREBOOT_WRITE_DONE` 和 `RAW66_GUEST_EXIT=0`。实测 OS 有 6,672 个常规文件，App 有 2,664 个。输出 `preboot.img` 仅完成 Preboot 准备，Data 卷和显卡驱动未改。APFS 元数据会变化，传盘时以本次输出的摘要为准。

### 区分共享缓存缺失与驱动安装失败

26B123 基础盘实测在单用户安装和普通启动时都能挂载 Preboot。但随后 `launchd` 加载 `/usr/lib/libSystem.B.dylib` 失败，PID 1 退出，此时还无法执行 `dd`。只看到 `dyld[1]: no shared cache available` 不能判错。可启动的工作盘也会先出现这行，随后会读到 `/System/Volumes/Preboot/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e`，并报告 `dyld cache mapped system-wide`。先核对这个分界，再查控制台应答和驱动安装。

## 5. 在平板上安装驱动并启动桌面

将已展开的盘传到平板的独立工作目录，核实整盘摘要和实际 inode，按[单用户初装步骤](../tools/gpu-native/launch/README.md#从-66-层盘首次启动)操作。26B123 已实测从新制盘进入单用户模式，经 `dd` 导入本轮驱动，补齐访客配置并冷启动进入 Finder。基础盘、展开后的预安装盘、已装驱动的工作盘是三个不同阶段，保留各自来源，避免用预安装盘覆盖已验证的工作盘。

<details>
<summary>使用自托管的 GitHub Actions 运行器制盘</summary>

[标准托管运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)的空间不足。已有专用 Linux 运行器时，可在私有仓库副本中手动执行 **Build macOS base disk on a self-hosted runner**，填写运行器上的缓存和输出绝对路径。成品留在该机器。

</details>
