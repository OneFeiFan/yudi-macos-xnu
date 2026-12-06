# 从公开源码构建运行组件

## 电脑端组件

在 Linux 或 WSL2 上安装 `git`、`python3`、`make` 和 `gcc-aarch64-linux-gnu`。克隆仓库，在仓库根目录运行 `python3 tools/build.py components --output out`。Anland APK 由单独的工作流构建。[本次 APK 构建](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47672259937) · [APK 签名与安装](INSTALL.md#3-安装-anland-并接入-magisk)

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

## 已恢复的宿主接口

守护进程现在直接编译 [display_gpu.c](../source/graphics/display-bridge/display_gpu.c)。实机 Adreno 725 用一块独立 DMA-BUF 写入四种颜色，10,240 个像素全部匹配，完成栅栏已触发，导入的图像已释放。此测试只覆盖宿主端。

可选的写入诊断接受当前客户端已登记的资源句柄（32 位），通过资源导出的 DMA-BUF 写入。旧版诊断发送页列表会收到参数错误。普通桌面呈现沿用共享帧路径。

## 访客启动条件

工作盘只提供磁盘内容。设备启动器还需要版本配对的内核集合（`kc.bin`）、`trustcache.bin`、卷标识和访客图形组件。12 月 7 日从备份恢复了 50,000,000,000 字节的工作盘，候选 Android 内核进入系统，DMA16 与 scanout 模块加载成功。macOS 桌面的验收仍待完成。[安装与配套文件](INSTALL.md)
