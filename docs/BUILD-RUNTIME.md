# 从公开源码构建运行组件

安装到平板请用[完整安装包](DEVICE-KIT.md)。需要修改组件时再按本页构建。下文保留部分早期构建记录，部署时请以同一版本的启动模板、摘要和安装脚本为准。

## 电脑端组件

在 Linux 或 WSL2 安装 `git`、`python3`、`make` 和 `gcc-aarch64-linux-gnu`。在仓库根目录运行以下命令，输出 Anland 守护进程和启动模块。

```bash
python3 tools/build.py components --output out
```

### 手动签名 Anland APK

普通安装通过 `yudi.py install` 完成。单独调试 APK 时，从安装包的 `anland/` 目录取得未签名 APK，在包外命名为 `anland-unsigned.apk`。使用 Android SDK Build Tools 和自己的长期密钥库，替换示例路径。覆盖安装需沿用原签名。[Android 签名指南](https://developer.android.com/studio/publish/app-signing)

```bash
zipalign -P 16 4 anland-unsigned.apk anland-aligned.apk
apksigner sign --ks /path/to/anland.jks --out anland-signed.apk anland-aligned.apk
apksigner verify anland-signed.apk
adb install -r anland-signed.apk
```

## Android 内核模块

先准备[配套的 FKI 内核构建树](KERNEL.md)。`KERNEL_OUT` 指向含有 `.config`、生成头、Makefile 和 `Module.symvers` 的内核输出目录，通常是 `out-fki-carve/common`。保留它所引用的源码和工具链。DMA16 和 scanout 使用该 ACK 的 Clang 12，XNU writer 使用完整 LLVM 14 工具链。电脑需要 `make` 和 `aarch64-linux-gnu-` 交叉工具。

```sh
export KERNEL_OUT=/absolute/path/to/out-fki-carve/common
export ACK_BIN=/absolute/path/to/clang-r416183b/bin
export LLVM14_BIN=/usr/lib/llvm-14/bin
bash tools/build-kmods.sh "$KERNEL_OUT" out/modules
```

脚本在输出目录中暂存源码，传入模块之间的符号版本。产物为 `yudi_dma16.ko`、`yudi_scanout.ko` 和 `xnu.ko`。在匹配的内核上按 DMA16、scanout、writer 的顺序接入。writer 启动访客时还需要该盘对应的固件和参数。

## ARM64 Linux 宿主显示组件

以下命令在 ARM64 Debian 的项目根目录执行。依赖包括 C 编译器、Git、patch、CMake、Meson、Ninja、pkg-config、Python 3 及 Mako、libdrm、GBM、EGL、libepoxy、Vulkan 和 PipeWire 的开发包。

```sh
mkdir -p out/upstream
git clone https://github.com/SuperTurtleDev/anland.git out/upstream/anland
git clone https://github.com/Droid-VM/virglrenderer.git out/upstream/virglrenderer
bash tools/build-host-display.sh out/upstream/anland out/upstream/virglrenderer out/display
```

脚本按提交号导出固定版本，叠加本仓库的 KGSL 和显示桥源码。产物为 `display-bridge`、`libdisplay_producer.so`、`libvirglrenderer.so.1` 和 `vgpu-daemon-m2v-fence`。这四个文件应配套部署。[宿主构建脚本](../tools/build-host-display.sh)

[GitHub ARM64 构建与下载](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/host-display.yml)上传两个归档。`yudi-host-display-linux-arm64` 包含四个运行文件、SHA-256 和源码提交号，供 ARM64 Linux chroot 使用，所需动态库可用 `ldd -r` 核对。`yudi-host-runtime-linux-arm64` 是自包含运行包（[tools/package-runtime-bundle.sh](../tools/package-runtime-bundle.sh)）：`bin/` 两个程序、`lib/` glibc loader 与全部依赖、`share/` Vulkan ICD 清单，直接以 `ld-linux --library-path` 启动，不需要 chroot。

运行包内的 Turnip 固定为 [lfdevs mesa-for-android-container](https://github.com/lfdevs/mesa-for-android-container) 的 `mesa-27.0.0-devel-20261025-r2` Debian trixie 构建（整包 SHA-256 `79e1aaf5a49e204fae68a5c87c76248701ba723f4349bda87d310f456c5705cf`）。Debian 官方源的 freedreno 在实机上 `vkEnumeratePhysicalDevices` 返回 `VK_ERROR_INITIALIZATION_FAILED`，不能替代该构建。

## 已恢复的宿主接口

守护进程现在直接编译 [display_gpu.c](../source/graphics/display-bridge/display_gpu.c)。实机 Adreno 725 用一块独立 DMA-BUF 写入四种颜色，10,240 个像素全部匹配，完成栅栏已触发，导入的图像已释放。完成这项宿主测试后，在 ARM64 Debian 13 上从 GitHub 重新克隆提交 `5cb927d`，用公开配方编出全部四个文件。守护进程的 SHA-256 为 `d9bd3ee0c990529b549a9c5739f6c74fc6dc26c9efe22b027a650159fc25c24d`，与本轮实机启动的文件一致。

可选的写入诊断接受当前客户端已登记的资源句柄（32 位），通过资源导出的 DMA-BUF 写入。旧版诊断发送页列表会收到参数错误。普通桌面呈现沿用共享帧路径。

## macOS 访客的 Metal 插件

本项目按运行进程选择架构。WindowServer 的加载记录明确要求 `arm64e`。新工作流为这一场景只编一个切片；普通 `arm64` 应用在自身进程加载 Metal 驱动时，兼容性需单独评估。上游的通用打包脚本为两类客户端保留了各自的切片。[单架构工作流](../.github/workflows/guest-metal.yml) · [上游通用打包脚本](../source/xnulinux/gpu/xnu-cpu-metal/scripts/build-bundle-universal.sh)

| 工作流 | 运行条件 | 产物与覆盖范围 |
| --- | --- | --- |
| Build public components | PR、匹配路径的推送或手动运行 | Linux Anland 守护进程和 Magisk 模块；盘装配测试使用合成输入 |
| Build yudi host display stack | 匹配路径的 main 推送或手动运行 | ARM64 Linux 上构建 renderer、GPU daemon、显示桥和 producer，上传 chroot 组件归档与自包含运行包（含 glibc 与 lfdevs Turnip） |
| Build patched Anland Android app | 匹配路径的 main 推送或手动运行 | 未签名的 Android APK |
| Build macOS base disk on a self-hosted runner | 私有仓库默认分支上手动运行，需专用 Linux runner | 在该机器上下载、校验和装配基础盘；公开仓库用户按[本地教程](BUILD-IMAGE.md)操作 |
| Build yudi Metal guest bundle (arm64e) | 匹配路径的 main 推送或手动运行 | 先上传插件前端、Rust 桥及 Vulkan loader 的中间产物；配套 Turnip 编译成功且单架构校验通过后才上传完整 bundle |

Android 内核模块按上文的内核配方编译。顶层工作流没有把这些产物、配套 KC 和基础盘装成可启动的 yudi 工作盘。

在 Apple Silicon Mac 上，使用工作流列出的 Xcode、Rust 和构建依赖，也可在仓库根目录依次运行 `bash tools/build-guest-metal.sh components out-arm64e` 和 `bash tools/build-guest-metal.sh bundle out-arm64e`。第一次调用使用新目录，第二次复用已生成的组件。流程对四个 Mach-O 逐一要求仅含 `arm64e`；归档及 SHA-256 文件供构建复核使用。平台加载和画面呈现须另行验收。

已在 Linux 上用 Apple SDK 交叉编出插件主源文件及 Rust 桥的 `arm64e` 目标代码。此配方在 macOS 上使用 Xcode 链接器生成最终 Mach-O。Turnip 使用 Droid-VM 锁定的 Mesa 提交和 Darwin 补丁序列，再覆盖此仓库的 yudi 源码和 ABI 头。已从 12 月 6 日清理前的源码备份中恢复传输层及配套 XnuDrm 客户端，归档中的传输头与本仓库逐字节一致。恢复的 `tu_knl_darwin_virtgpu.cc` 的 SHA-256 是 `b147fd16f2238d35b94a04577a6eeebff83fdbb2710670e5954c1bd062ff90c2`。构建时一起编译 `yudi_xnudrm.c`，并在打包前检查驱动导出的 Vulkan 入口和未解析的传输符号。12 月 7 日在 WSL 中用 macOS 26.1 SDK、Clang 21 和 ld64 956.6 链接得到仅含 `arm64e` 的 Turnip 动态库。13 个 `dwv_*` 调用及 3 个 XnuDrm 客户端调用均有定义，最终库导出了 `vk_icdGetInstanceProcAddr`。这次验收覆盖驱动构建与链接。[传输层源码](../source/graphics/turnip/tu_knl_darwin_virtgpu.cc) · [XnuDrm 客户端](../source/graphics/turnip/yudi_xnudrm.c)

拿到候选包后，可在有 Xcode 命令行工具的 macOS 上逐项检查 WindowServer 所需切片（从包含该 bundle 的目录执行）：

```sh
(
  set -eu
  contents=XnuCpuMetal.bundle/Contents
  for file in MacOS/XnuCpuMetal Frameworks/libxnu_m2v.dylib Frameworks/libvulkan.1.dylib Frameworks/libvulkan_virtio.dylib; do
    lipo "$contents/$file" -verify_arch arm64e
  done
)
```

[GitHub Metal 构建与下载](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/guest-metal.yml)中完整成品名为 `yudi-guest-metal-arm64e`，内含 bundle 归档和 SHA256SUMS。`yudi-metal-components-arm64e` 是中间产物，安装时使用完整成品。

安装到现有工作盘时，先用 [`prepare-hostdisk-payload.py`](../tools/prepare-hostdisk-payload.py) 把 bundle 归档转换成按 4096 字节补齐的 hostdisk payload，再按[访客 bundle 安装流程](INSTALL-GUEST-BUNDLE.md)执行签名校验、替换和回滚。只复制归档到 Android 存储不会改变访客中的 `/Library/GPUBundles/XnuCpuMetal.bundle`。

这个检查只确认架构。实际加载结果和平台签名限制见下节。

手动部署已有的测试盘，可查阅[访客图形插件安装](INSTALL-GUEST-BUNDLE.md)和[平板端安装](INSTALL-ON-DEVICE.md)。首次安装请沿用完整安装包的流程。

## 访客启动条件

工作盘只提供磁盘内容。设备启动器还需要版本配对的内核集合（`kc.bin`）、`trustcache.bin`、卷标识和访客图形组件。12 月 7 日从备份恢复了 50,000,000,000 字节的工作盘，候选 Android 内核进入系统，DMA16 与 scanout 模块加载成功。[安装与配套文件](INSTALL.md)

用恢复工作盘启动 macOS 27.2（26B123）时，访客已运行到 loginwindow。WindowServer 加载盘内的 `XnuCpuMetal.bundle` 时报告 `have 'arm64', need 'arm64e'`，随后因找不到 Metal 设备退出。桥已建立共享池，收到的桌面内容帧为零。若遇到同一现象，先核对访客插件及其配套动态库的架构。只看到 loginwindow 进程不能确认桌面已显示。

另在同一工作盘原样安装上游 v2026.12.5 的发布包。插件和四个动态库均含 `arm64e`，归档 SHA-256 与上游清单相符，访客内严格签名校验通过。WindowServer 加载时，内核报告 `library_validation_failure`，原因是平台进程拒绝非平台插件。回查启动脚本后确认该轮自定义探针也覆盖了通用启动器默认值，并漏传 `amfi_get_out_of_my_way=1`，所以该结果不能证明插件在历史开发启动配置下不可加载。[上游发布包与校验文件](https://github.com/AFK-surf/xnulinux/releases/tag/v2026.12.5)

本项目 XNU 补丁在 `amfi_get_out_of_my_way=1` 时跳过 Library Validation。`lp-sip0=2` 只开放 `/Library/GPUBundles` 的 SIP 路径权限。当前通用启动器默认传入 `amfi_get_out_of_my_way=1 lp-sip0=2050`，但自定义 `BOOTARGS` 会整体替换默认值，必须显式保留所需参数。AMFI 参数会广泛放宽签名、库加载和 JIT 检查，只用于个人开发测试。12 月 7 日完整 yudi Metal 包的 GitHub 构建成功；补回参数后的最小加载验收在 2026-12-08 随 arm64e 指针认证修复一起完成，显示桥以共享单拷贝呈现帧。[云端构建和部署结果](REPRODUCIBILITY.md)
