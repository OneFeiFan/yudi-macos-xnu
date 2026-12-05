# yudi Android FKI 内核

早期组合验收使用小米 Pad 6 Max `yudi`、Android 16 和 Linux 5.10.272。Android 内核需要内置 `CONFIG_FKI=y`，并为 XNU 访客划出专用内存。`xnu.ko`、`yudi_dma16.ko` 和原厂 KGSL 必须与 Android 内核 ABI 匹配。

## 下载并应用 FKI 补丁

[内核预发布](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.1)与[补丁下载](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/download/yudi-fki-5.10.272-pre.1/yudi-fki-gki-5.10.272.patch)均在独立的 yudi 内核仓库。标签建立在公开内核基座 `7737c7f646063a874016b6fc04828d89befff904` 上，只增加补丁文件。下载标签后执行：

```sh
git clone --branch yudi-fki-5.10.272-pre.1 \
  https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max.git yudi-gki
cd yudi-gki
git apply --check --directory=source patches/yudi-fki-gki-5.10.272.patch
git apply --directory=source patches/yudi-fki-gki-5.10.272.patch
```

## 构建与启动包配对

将应用补丁后的 `source/` 放入匹配的 ACK 构建环境，作为 `common/`。复用基座的 `build/`、`prebuilts/` 和 KMI 配方，再按内核仓库的说明执行构建。预发布补丁应用后的 20 个文件已逐字节与留存 FKI 构建树核对。 [固定基座的编译说明](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/7737c7f646063a874016b6fc04828d89befff904/docs/building.md)

刷入平板前仍要得到与自己的 Android 固件、ramdisk、槽位和外部模块配套的 boot 镜像。预发布下载的是补丁。 [平板安装与回滚](INSTALL.md) · [项目基线清单](SOURCE-MANIFEST.md)
