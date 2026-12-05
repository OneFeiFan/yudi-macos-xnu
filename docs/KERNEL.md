# yudi Android FKI 内核

早期组合验收采用小米 Pad 6 Max `yudi`、Android 16 和 5.10.272。Android 内核包含 FKI，并为 XNU 访客划出专用内存区。`xnu.ko`、`yudi_dma16.ko` 和原厂 KGSL 必须同时满足内核 ABI。

## 获取源码并应用补丁

固定基座为公开 yudi GKI 仓库的 `7737c7f646063a874016b6fc04828d89befff904`。它已包含常规平板内核改动。这里补充用于 macOS 宿主的 FKI 内核差异，包含内置 FKI、ARM64 入口与内存预留、设备树和 ABI 构建清单。本次逐文件核对公开基座上应用后的 20 个文件，均与留存 FKI 构建树一致。 [固定内核基座与编译说明](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/7737c7f646063a874016b6fc04828d89befff904/docs/building.md) · [FKI 补丁](../source/android-kernel/yudi-fki-gki-5.10.272.patch)

在本仓库的根目录执行下列命令。`kernel_env` 选一个新的构建工作区。构建工具和源码来源见上面的内核编译说明。

```sh
project=$(pwd)
git clone --branch pad6max https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
git -C yudi-gki checkout --detach 7737c7f646063a874016b6fc04828d89befff904
kernel_env="$HOME/yudi-fki-build"
mkdir -p "$kernel_env"
test ! -e "$kernel_env/common" && cp -a yudi-gki/source "$kernel_env/common" || exit 1
cd "$kernel_env/common"
git apply --check "$project/source/android-kernel/yudi-fki-gki-5.10.272.patch"
git apply "$project/source/android-kernel/yudi-fki-gki-5.10.272.patch"
```

在 `kernel_env` 下按基座文档准备配套 ACK 的 `build/` 与 `prebuilts/`，沿用匹配的 Clang 和 KMI 配方。内核构建命令在该目录运行。

```sh
cd "$kernel_env"
SKIP_MRPROPER=1 SKIP_CP_KERNEL_HDR=1 \
BUILD_CONFIG=common/build.config.gki.aarch64 \
OUT_DIR="$kernel_env/out-fki" \
bash build/build.sh -j"$(nproc)"
```

产物在 `out-fki/dist/`。据构建的 `Module.symvers` 核对外部模块版本，再按同固件的 boot 格式、ramdisk、命令行和设备树打包。原厂 `vendor_boot`、`vendor_dlkm` 与 KGSL 由设备的匹配固件提供。验收配置和安装顺序见 [安装手册](INSTALL.md) 与 [源码清单](SOURCE-MANIFEST.md)。

本次发布核验的是 FKI 补丁的源码回放。完整内核、板级启动镜像与旧实机产物的逐字节重建仍待验证。`source/xnulinux/` 里的通用 Linux 移植代码，以及 `source/yudi-integration/host/boot/` 内不同日期的打包示例，分别用于参考各自环境。

内核补丁保留 Linux FKI 源文件的许可证声明，并沿用固定内核基座的许可。 [Linux 内核许可证](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/7737c7f646063a874016b6fc04828d89befff904/source/COPYING)
