# 只在平板上安装访客图形 bundle

> **当前 Actions 候选**请先读[免编译安装包指南](DEVICE-KIT.md)。下文的早期构建记录可能引用专用路径、旧版固件和启动参数，请勿与当前安装包混用。以包内的启动模板、摘要及安装事务为准。

这份说明覆盖「不再用电脑」的那一段流程：把 GitHub Actions 构建出的访客
bundle 装进工作盘，并在平板本机上启动 macOS 桌面。构建由 Actions 完成，
下载、校验、安装、启动都在平板里完成。

## 适用范围

本流程从「工作盘、KC、trust cache、启动模块、chroot 宿主组件都已就位」
开始。以下环节仍然需要一台电脑（或一次性准备），不属于本文范围：

- 生成 macOS 基础盘（[BUILD-IMAGE](BUILD-IMAGE.md)，约 130 GB）；
- 编译/刷入 FKI 内核与 boot 镜像（[KERNEL](KERNEL.md)）；
- 从 IPSW 提取 KC 和 trust cache（[KERNEL](KERNEL.md)）；
- 首次构建宿主显示组件与 `xnu.ko`、`yudi_dma16.ko`、`yudi_scanout.ko`
  （[BUILD-RUNTIME](BUILD-RUNTIME.md)）；产物之后的部署与替换可以直接在
  平板上完成。

平板上需要：可用的 KernelSU root shell（任意带 `su` 的终端应用即可）、
Anland 消费端应用、以及一个已经按 [INSTALL](INSTALL.md) 配置好的工作盘。

## 1. 获取产物

任选一种：

- **GitHub Release（推荐，无需登录）**：仓库发布页上每个 `v*` 标签附有
  - `yudi-payload.img`
  - `guest-install.sh`
  - `yudi-on-device-tools.tar.gz`
  - `guest-metal.trustcache`、`guest-metal-trustcache.json`
  - `RELEASE-SHA256SUMS`、`SHA256SUMS`、`MANIFEST.json`

  在平板浏览器里直接下载到 `Download` 目录。
- **Actions 产物（需在平板浏览器登录 GitHub）**：打开对应
  `Build yudi Metal guest bundle (arm64e)` 运行的 `yudi-guest-metal-arm64e`
  产物，下载其中的 `yudi-payload.img`、`guest-install.sh` 和
  `yudi-on-device-tools.tar.gz`。

产物由 Actions 在同一轮构建里生成：`yudi-payload.img` 是补齐到 4096 字节
的 hostdisk 镜像，`guest-install.sh` 已经把本次构建的归档、payload 和各组件
SHA-256 写死，安装时逐个校验。

同一轮还会从最终签名后的 bundle 提取每个 Mach-O 的 CodeDirectory 哈希，
生成 `guest-metal.trustcache` 和逐文件清单 `guest-metal-trustcache.json`。
`MANIFEST.json` 记录缓存的 SHA-256、条目数和各组件的 CodeDirectory 哈希。
`codesign --verify` 成功证明文件签名结构有效，桌面启动还要求访客加载的
开发信任缓存覆盖这组实际二进制。

这个补充缓存只包含本轮 bundle 的组件。首次准备和每次更新 bundle 时，
需要在构建主机或已配好 Python 3 的终端环境中，用随工具包提供的脚本
将它们配入这份工作盘的完整启动缓存。以解压的最终 bundle 为输入：

```sh
python3 tools/build-guest-trustcache.py \
    --base firmware-current/trustcache.bin \
    --output firmware-next/trustcache.bin \
    --manifest firmware-next/trustcache-manifest.json \
    XnuCpuMetal.bundle
```

先建立独立的 `firmware-next` 目录，保留当前固件目录供回滚。脚本保留原缓存
的全部条目，对新条目排序、去重，并从签名中的 CodeDirectory 计算哈希。
更新启动器对应版本的固件路径和缓存摘要，使 KC、完整缓存和 bundle 配套。
已有启动器会核对固定摘要，文件名相同并不能证明已经加载了新缓存。
启动时还需有加载成功回执，并核对 WindowServer 实际加载的插件身份。


## 2. 在平板上准备

在终端应用里：

```sh
su
mkdir -p /data/local/tmp/yudi-release
cd /data/local/tmp/yudi-release
tar -xzf /sdcard/Download/yudi-on-device-tools.tar.gz
cp /sdcard/Download/yudi-payload.img /sdcard/Download/guest-install.sh .
sha256sum -c /sdcard/Download/SHA256SUMS 2>/dev/null || true
```

检查前置条件（路径按你的设备布局调整，脚本都支持环境变量覆盖）：

```sh
ls /data/local/tmp/xnu-native-e2e-test/keystore.bin
ls /data/local/tmp/yudi-redeploy-20261207/work-disk.img
ls /data/local/tmp/yudi-commit-rollout-20261206/firmware/kc.bin
ls /data/local/tmp/yudi-commit-rollout-20261206/firmware/trustcache.bin
ls /data/local/tmp/display_daemon.sock
ls /data/local/chroots/debian-arm64/rootfs/tmp/yudi-github-20261207/
```

## 3. 安装（自动完成单用户启动、事务安装和重启）

```sh
su -c 'sh /data/local/tmp/yudi-release/tools/on-device/install-guest-bundle.sh \
    /data/local/tmp/yudi-release/yudi-payload.img \
    /data/local/tmp/yudi-release/guest-install.sh'
```

脚本会：

1. 关闭 SELinux enforcing，加载 `yudi_dma16.ko`、`yudi_scanout.ko`，以单用户
   模式加载 `xnu.ko`，把 payload 作为只读 hostdisk 暴露给访客；
2. 等访客出现单用户 shell 后，把 `guest-install.sh` 写进访客并执行；
3. 事务安装：校验 payload 和各组件哈希、验证 bundle 签名、把当前 bundle
   重命名为备份、复制新 bundle、复验哈希和签名；任何一步失败都会回滚并
   再次验证回滚结果；
4. 成功后同步并重启平板。

成功时最后几行包含 `YUDI_INSTALL_OK <主程序哈希> <m2v 哈希>` 和
`YUDI_ON_DEVICE_INSTALL_OK`。失败时访客停在单用户模式，按输出的
`YUDI_INSTALL_FAIL ...` 排查；备份路径为
`/Library/GPUBundles/.yudi-install-backup-<backup_tag>`（见 `MANIFEST.json`）。

## 4. 重启后启动桌面

平板重启完成后：

```sh
su -c 'sh /data/local/tmp/yudi-release/tools/on-device/start-desktop.sh zero-diag-<你的tag>'
```

脚本加载两个 provider 模块并运行 `tools/device-launch/start.sh`，后者拉起
显示桥和宿主守护进程。验收看：

```sh
tail -f /data/local/tmp/xnu-native-e2e-test/visible-ab/zero-diag-<tag>.bridge.log
```

出现 `source=shared` 且 `presented` 持续增长即为通过；对应
`<tag>.frames.csv` 每行应为 `shared,1,0`。平板屏幕由 Anland 消费端显示桌面。

## 回滚

单用户 shell 中（`install-guest-bundle.sh` 失败时访客已停在单用户）：

```sh
ls /Library/GPUBundles/ | grep yudi-install-backup
mv /Library/GPUBundles/XnuCpuMetal.bundle /private/var/tmp/failed-bundle
mv /Library/GPUBundles/.yudi-install-backup-<tag> /Library/GPUBundles/XnuCpuMetal.bundle
codesign --verify --deep --strict /Library/GPUBundles/XnuCpuMetal.bundle
```

`/private/var/tmp` 的旧暂存目录会占用 Data 卷空间；安装前如果空间紧张
（`df -k /System/Volumes/Data` 可用低于约 256 MB），先确认后删除
`/private/var/tmp/yudi-*` 里已经废弃的安装临时目录。

## 安全提示

该开发流程使用 `amfi_get_out_of_my_way=1` 等参数放宽代码签名检查，只适用于
个人测试设备。生产配置需要专用的签名和 trust cache。
