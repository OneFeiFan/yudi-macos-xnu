# yudi Android FKI 内核

[同一内核的 Android 与 macOS 两种内存配置](DUAL-BOOT-STUDY.md#复现同一内核的两种配置)目前只做了离线验证，常规安装仍按本文执行。

开发中的[分段内存实验](FKI-EXTENTS.md)复用当前 FKI 接口，默认关闭。

独立启动的 16 GB 测试机先用 `4a478ef8` 移除了 `mem=8G` 和固定预留，随后换用 **Boot `691f9d17`、Image `89829edd`**。后者已在[独立桌面](REC-JOINT-DAY.md)使用，包含 [FKI 补充分配](REC-FIT.md)。这项改动未包含在 `pre.2` 中。

### 独立启动源码对照

| 版本 | 源码和工具 | 使用范围 |
| --- | --- | --- |
| 12 月 28 日实机 | [FKI fc0dfd53](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1) · [橙狐 8128b367](https://github.com/OneFeiFan/device_xiaomi_yudi/tree/8128b3673b7e993a94ce106b0fc2599ecc3f7f77/macos) | [运行包 `4aa986db`](REC-WIFI-CONNECTION.md)。两份源码均有配套摘要，未发布新刷机镜像 |
| Android 开发 | [普通内核 5db9ef9b](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/5db9ef9b0e9bfd1eea8884a93f790285efebc8e4) | 应用 72 份通用修复，尚未实机验收 |
| FKI 开发 | [访客宿主内核 b8c055f9](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/b8c055f96406dcc19a5db379ada6056838791cb8) | 72 份通用修复及 1 份 FKI 专用修复，尚未实机验收 |

复现实机时使用第一行。橙狐的 `macos/integration` 子模块固定到 `c41dace2`，需单独初始化。内核开发分支和实机分支各自保留源码，勿混合使用。

## 如何选择内核

先核对 Android 宿主内核，再准备 macOS 系统盘。宿主内核由[独立内核项目](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases)发布。macOS 安装器可以下载匹配的启动镜像，刷写 Android 分区由设备持有人另行完成。

2026 年 12 月 12 日完成内核对照，12 月 13 日发布 `pre.2`。表中列出 SHA-256 前八位。`Image` 指内核本体，`boot.img` 还包含启动配置等内容，核对时请使用同一列。

| 版本 | `Image` | `boot.img` | 验证范围 |
| --- | --- | --- | --- |
| 12 月 12 日实测版 | `958a83d6` | `0b868ade` | [实机桌面和组合压力测试](DEVICE-20261212.md#独立工作盘组合压力测试)通过，记录到三次非致命合成等待超时 |
| [开发预发布 pre.2](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2) | `46dc5ca9` | `57fbe974` | 离线接口和安装器文件校验通过，尚未实机启动 |
| 旧预发布 `pre.1`（已撤下） | `42a8619c` | `642ea309` | 缺少 `fki_file_sync`，无法加载当前 `xnu.ko` |

**已有兼容内核的平板可继续使用原版。** 按[安装前检查](INSTALL.md#1-安装-yudi-专用-android-内核)核对机型、版本、root 和三个 FKI 接口。仅看到 `5.10.272` 不能判断是否兼容。使用原厂内核或缺少上述接口时，先确认有匹配本机固件的启动镜像。找不到可用版本时，在下载系统盘之前停止。

## 下载配套发布件

当前 [`yudi-fki-5.10.272-pre.2`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2) 提供一份 192 MiB 的 Android 启动镜像，沿用 16 GB 测试机的 KernelSU ramdisk 和启动参数。若要固定下载此版，在解压后的 macOS 安装包目录运行下列命令。

```bash
python3 -B yudi.py kernel --tag yudi-fki-5.10.272-pre.2
```

手动下载时请将 [`yudi-5.10.272-fki9-carve7424-sync-boot.img`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.2/yudi-5.10.272-fki9-carve7424-sync-boot.img) 和 [`SHA256SUMS`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.2/SHA256SUMS) 放在同一目录，运行 `sha256sum -c SHA256SUMS`。镜像 SHA-256 为 `57fbe97405d2d193903fc5f9a5829f4cfaffc93e723c484de94c230f851aa809`。校验通过只代表文件一致。请先核对设备、固件和恢复条件。

不指定版本时，运行 `python3 -B yudi.py kernel`。下载器从内核项目的 Releases 列表中选择 yudi FKI 5.10.272 发布件，包括预发布。也可用 `--tag` 指定版本。只接受唯一的 boot 镜像及对应 SHA256SUMS，并比对 GitHub 提供的摘要。缺失或歧义时停止。已知不兼容的 pre.1 及其镜像摘要都在排除范围内。没有可用新版本时不会回退下载旧版。下载完成后请依照内核项目说明核对机型、固件、启动配置、备份和安装条件。

## 运行时模块

本仓库只构建 xnu、yudi_dma16、yudi_scanout 三个外部模块。手动构建使用配套源码 `82bdfaa` 准备头文件，执行 `modules_prepare`。不生成 Android Image。所用[符号版本表](../.github/abi/yudi-5.10.272.symvers)从两次一致的公开构建导出，仅含三个模块用到的 143 个内核符号。另有 4 项模块间导出，包含重复引用共检查 178 项。若更新外部内核 ABI，应由内核项目提供匹配的导出表。符号校验不覆盖原厂 KGSL、设备固件或内存划分的兼容性。

## 新增的磁盘同步接口

macOS 通过 [XnuDisk::doSynchronize](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp#L220) 请求将已写的数据持久化。`xnu.ko` 处理 [DISK_SYNC 调用](../source/xnulinux/xnu-ko/xnu_main.c#L596) 时传入 [disk= 打开的主工作盘](../source/xnulinux/xnu-ko/xnu_main.c#L1963)。Android FKI 的 [fki_file_sync](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source/drivers/fki/fki_main.c#L1227-L1250) 调用 Linux `vfs_fsync(file, 0)`，等待该镜像文件待写的数据和相关元数据落盘，失败则把错误传回访客。此调用不重写整张镜像，也不操作 Android boot、GPU 缓冲或只读安装载荷。它只能降低已完成同步的数据丢失风险，无法修复已损坏的卷或保证未同步的修改。

## 重编结果与实机版本的差异

从[内核源码 `82bdfaa`](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source)使用 Android Clang 12.0.5 重编。两版配置的差别是 ABI 白名单所在路径，名单内容一致。封装沿用实机版的 ramdisk 和启动参数。

- 7,346 个导出项的名称、CRC、导出类别和命名空间一致，包括 `fki_file_sync`、`fki_net_send`、`fki_net_recv`。
- 三个项目模块的 178 个导入项、设备 KGSL 和 DRM 模块的 1,260 个导入项均能匹配。检查覆盖这套模块与实机固件组合。
- 两版 `.text`、`.init.text`、`.exit.text` 的摘要不同，链接布局也发生了变化。接口一致仍不能保证启动、内存预留和 GPU 运行表现相同。
- 发布后核对了公开下载入口的文件头和 GitHub 记录的完整文件摘要。安装器从发布列表自动选中 `pre.2`，用远端 `SHA256SUMS` 复核了本地缓存的完整镜像。未刷写平板。

## 直接取得完整 FKI 源码

```sh
git clone --branch codex/yudi-fki-5.10.272 https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
cd yudi-gki
git checkout --detach 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d
```

此提交的 `source/` 已包含 FKI 改动。71,063 个源码树条目已与保留的 `fki-root/common` 逐项比对，一致。使用这条路径可以直接进入构建步骤。无需再次应用旧标签中的补丁。

## 构建与启动包配对

将上述固定提交中的 `source/` 放入匹配的 ACK 构建环境，作为 `common/`。复用基座的 `build/`、`prebuilts/` 和 KMI 配方，再按内核仓库的说明执行构建。[固定基座的编译说明](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/7737c7f646063a874016b6fc04828d89befff904/docs/building.md)

自行构建时，boot 镜像仍须与自己的 Android 固件、ramdisk、槽位和外部模块配对。[平板安装与回滚](INSTALL.md) · [项目基线清单](SOURCE-MANIFEST.md)

## 旧版本存档，仅用于此前的配套组件

早期 `pre.1` 的 FKI9 启动镜像已撤下。核对环境为小米 Pad 6 Max 14、设备代号 `yudi`、HyperOS `OS3.0.306.4.WMHCNXM`、Linux `5.10.272`。这份镜像包含 KernelSU ramdisk。它的命令行使用 `mem=8G`、`fki.carve_mb=7424` 与 `fki.carve_shm_mb=1024`。

以下步骤只用于复查早期基座。使用当前完整源码时跳过这部分。

### 下载并应用 FKI 补丁

[内核补丁](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/a6faf074b07778446eff37ae78a2c13797e317ac/patches/yudi-fki-gki-5.10.272.patch)在独立 yudi 内核仓库。该提交基于公开内核基座 `7737c7f646063a874016b6fc04828d89befff904`，只增加补丁文件。若要复现旧基座，请运行下列命令。

```sh
git clone --branch codex/yudi-fki-5.10.272 \
  https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
cd yudi-gki
git checkout --detach a6faf074b07778446eff37ae78a2c13797e317ac
git apply --check --directory=source patches/yudi-fki-gki-5.10.272.patch
git apply --directory=source patches/yudi-fki-gki-5.10.272.patch
```
