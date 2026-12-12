# yudi Android FKI 内核

> **2026-12-12 访客驱动要求**　新 `xnu.ko` 引用了 `fki_file_sync`。早期 `pre.1` 的 boot 归档摘要以 `642ea309` 开头，解出的内核摘要以 `42a8619c` 开头，没有这个导出，不能用来加载本次模块。已运行版本的内核摘要以 `958a83d6` 开头。即便同为 5.10.272 也要检查接口。已有匹配内核的设备无需重刷。

在已取得 root 的目标 Android 上运行 `grep -w fki_file_sync /proc/kallsyms` 初筛。完整匹配还需要核对所有导入接口的版本。云端 [Build yudi FKI modules](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/fki-modules.yml) 同一次构建保存 3 个模块、接口版本清单及独立的 `yudi-fki-5.10.272-Image`。后者是原始 Linux 内核，**不要直接刷向 boot 分区**。制作 boot 还需要对应机型的启动头、内存参数、ramdisk 和设备适用的完整性验证流程。该步骤目前仍需按设备处理。

早期组合验收使用小米 Pad 6 Max `yudi`、Android 16 和 Linux 5.10.272。Android 内核需要内置 `CONFIG_FKI=y`，并为 XNU 访客划出专用内存。`xnu.ko`、`yudi_dma16.ko` 和原厂 KGSL 必须与 Android 内核 ABI 匹配。

## 自动装配与检查

新版[安装包](DEVICE-KIT.md#自动安装入口)包含 `android/Image`，打包时比对内核配置、完整符号版本表及三个模块的导入表。安装前另核对模块间的四个导出。用 `yudi.py boot` 可本地生成待签名输入。该步骤不写设备分区，也无法证明厂商驱动兼容性。经设备签名和实机验收前，旧预发布仅作为存档。

## 新增的磁盘同步接口

macOS 通过 [XnuDisk::doSynchronize](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp#L220) 请求将已写的数据持久化。`xnu.ko` 处理 [DISK_SYNC 调用](../source/xnulinux/xnu-ko/xnu_main.c#L596) 时传入 [disk= 打开的主工作盘](../source/xnulinux/xnu-ko/xnu_main.c#L1963)。Android FKI 的 [fki_file_sync](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_main.c#L1227-L1250) 调用 Linux `vfs_fsync(file, 0)`，等待该镜像文件待写的数据和相关元数据落盘，失败则把错误传回访客。此调用不重写整张镜像，也不操作 Android boot、GPU 缓冲或只读安装载荷。它只能降低已完成同步的数据丢失风险，无法修复已损坏的卷或保证未同步的修改。

## 旧版本存档，仅用于此前的配套组件

预发布提供早期实机曾使用的 FKI9 boot 镜像。核对环境为小米 Pad 6 Max 14、设备代号 `yudi`、HyperOS `OS3.0.306.4.WMHCNXM`、Linux `5.10.272`。这份镜像包含 KernelSU ramdisk。它的命令行使用 `mem=8G`、`fki.carve_mb=7424` 与 `fki.carve_shm_mb=1024`。

[预发布](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.1) · [下载 Android boot 镜像](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.1/yudi-5.10.272-fki9-carve7424-shm1024-ksu-boot.img) · [下载 SHA256SUMS](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.1/SHA256SUMS)

也可在电脑上用命令下载和校验：

```sh
mkdir -p yudi-fki9-download
cd yudi-fki9-download
curl --fail --location --remote-name 'https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.1/yudi-5.10.272-fki9-carve7424-shm1024-ksu-boot.img'
curl --fail --location --remote-name 'https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.1/SHA256SUMS'
sha256sum --check SHA256SUMS
```

请先确认自己的机型和固件一致，再按 [平板安装与恢复](INSTALL.md#1-安装-yudi-专用-android-内核) 做备份、试启动和安装。

## 直接取得完整 FKI 源码

```sh
git clone --branch codex/yudi-fki-5.10.272 https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
cd yudi-gki
git checkout --detach 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d
```

此提交的 `source/` 已包含 FKI 改动。71,063 个源码树条目已与保留的 `fki-root/common` 逐项比对，一致。使用这条路径可以直接进入构建步骤。下一节供需要在旧基座上重放补丁的构建者使用。

## 下载并应用 FKI 补丁

[内核补丁](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/yudi-fki-5.10.272-pre.1/patches/yudi-fki-gki-5.10.272.patch)在独立 yudi 内核仓库。标签建立在公开内核基座 `7737c7f646063a874016b6fc04828d89befff904` 上，只增加补丁文件。下载标签后执行：

```sh
git clone --branch yudi-fki-5.10.272-pre.1 \
  https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
cd yudi-gki
git apply --check --directory=source patches/yudi-fki-gki-5.10.272.patch
git apply --directory=source patches/yudi-fki-gki-5.10.272.patch
```

## 构建与启动包配对

将应用补丁后的 `source/` 放入匹配的 ACK 构建环境，作为 `common/`。复用基座的 `build/`、`prebuilts/` 和 KMI 配方，再按内核仓库的说明执行构建。预发布补丁应用后的 20 个文件已逐字节与留存 FKI 构建树核对。 [固定基座的编译说明](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/7737c7f646063a874016b6fc04828d89befff904/docs/building.md)

自行构建时，boot 镜像仍须与自己的 Android 固件、ramdisk、槽位和外部模块配对。公开补丁与上面的实机归档镜像之间的逐字节重建仍待验证。 [平板安装与回滚](INSTALL.md) · [项目基线清单](SOURCE-MANIFEST.md)
