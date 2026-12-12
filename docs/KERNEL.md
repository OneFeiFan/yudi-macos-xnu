# yudi Android FKI 内核

> **2026-12-12 访客驱动要求**　新 `xnu.ko` 引用了 `fki_file_sync`。早期 `pre.1` 的 boot 归档摘要以 `642ea309` 开头，解出的内核摘要以 `42a8619c` 开头，没有这个导出，不能用来加载本次模块。已运行版本的内核摘要以 `958a83d6` 开头。即便同为 5.10.272 也要检查接口。已有匹配内核的设备无需重刷。

Android 内核由[配套内核项目](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)单独编译、打包和发布。已运行配套 FKI 的设备继续用现有内核。升级 macOS 组件不会触发 Android 刷机。

## 下载配套发布件

在安装包目录执行 `python3 -B yudi.py kernel`。下载器从内核项目的 Releases 列表中选择 yudi FKI 5.10.272 发布件，包括预发布。也可用 `--tag` 指定版本。只接受唯一的 boot 镜像及对应 SHA256SUMS，并比对 GitHub 提供的摘要。缺失或歧义时停止。已知不兼容的 pre.1 及其镜像摘要都在排除范围内。没有可用新版本时不会回退下载旧版。下载完成后请依照内核项目说明核对机型、固件、启动配置、备份和安装条件。

## 运行时模块

本仓库只构建 xnu、yudi_dma16、yudi_scanout 三个外部模块。手动构建使用配套源码 `82bdfaa` 准备头文件，执行 `modules_prepare`。不生成 Android Image。所用[符号版本表](../.github/abi/yudi-5.10.272.symvers)从两次一致的公开构建导出，仅含三个模块用到的 143 个内核符号。另有 4 项模块间导出，包含重复引用共检查 178 项。若更新外部内核 ABI，应由内核项目提供匹配的导出表。符号校验不覆盖原厂 KGSL、设备固件或内存划分的兼容性。

## 新增的磁盘同步接口

macOS 通过 [XnuDisk::doSynchronize](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp#L220) 请求将已写的数据持久化。`xnu.ko` 处理 [DISK_SYNC 调用](../source/xnulinux/xnu-ko/xnu_main.c#L596) 时传入 [disk= 打开的主工作盘](../source/xnulinux/xnu-ko/xnu_main.c#L1963)。Android FKI 的 [fki_file_sync](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_main.c#L1227-L1250) 调用 Linux `vfs_fsync(file, 0)`，等待该镜像文件待写的数据和相关元数据落盘，失败则把错误传回访客。此调用不重写整张镜像，也不操作 Android boot、GPU 缓冲或只读安装载荷。它只能降低已完成同步的数据丢失风险，无法修复已损坏的卷或保证未同步的修改。

## 旧版本存档，仅用于此前的配套组件

预发布提供早期实机曾使用的 FKI9 boot 镜像。核对环境为小米 Pad 6 Max 14、设备代号 `yudi`、HyperOS `OS3.0.306.4.WMHCNXM`、Linux `5.10.272`。这份镜像包含 KernelSU ramdisk。它的命令行使用 `mem=8G`、`fki.carve_mb=7424` 与 `fki.carve_shm_mb=1024`。

旧版只供历史环境查阅。请使用上方的下载入口。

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
