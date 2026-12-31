# 独立重建 Linux 宿主工具

这组入口只生成宿主文件。输出不能单独启动 macOS，也不代表完整系统通过验收。构建不接触平板，不使用原运行包、旧模块或旧显示桥。

## 固定输入

在 Linux x86_64 或 WSL 安装 bubblewrap、Git、GNU Make、GNU patch、ARM64 交叉 GCC 11.4.0 和 Binutils 2.38。把下列输入放在源码仓库之外，或置于忽略的本机目录 `private/native-26B123/`。只需准备所选目标的依赖。保留上游许可证。请勿把工具链、设备镜像或私有输入提交到 Git。

| 路径 | 来源及校验 |
| --- | --- |
| `tools/python/bin/python3` | Python 3.11.18，配套 pyelftools 0.32、capstone 5.0.9 |
| `tools/go/bin/go` | Go 1.25.0 官方 Linux amd64 工具链。构建离线运行，禁用工具链下载和模块代理 |
| `host/anland` | [Anland](https://github.com/SuperTurtleDev/anland/tree/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d) 本地 Git 检出。按指定提交导出生产端 C 源码，临时编译链接库 |
| `host/include` | Ubuntu Vulkan 开发头文件（vulkan 和 vk_video），PipeWire 和 SPA 开发头文件（1.0.5-1） |
| `host/lib` | Ubuntu ARM64 的动态加载器、libc、libm、libpipewire 和 libvulkan。文件名与每项内容见 [sysroot.sha256](sysroot.sha256) |
| `wifi` | [Wi-Fi 源码与上游开发包](../wifi/README.md) |
| `android.img` | 本机原始 Android Boot v4，SHA-256 为 `4a478ef84f4476c960286fc8cb92e9cf389a0a089db598db9dc287cad3a1f0fa`。仅生成 Boot 时需要 |

## 构建与核对

从主仓根目录执行。输出目录必须是新路径。每个入口独立运行。宿主程序和 Wi-Fi 构建只挂载项目源码、声明的工具和输入，禁用网络，并在临时空目录中生成中间文件。

~~~sh
set -eu
P="$PWD/private/native-26B123"
OUT="$PWD/out/native-check"
bash tools/reproduce/isolated.sh host "$P" "$OUT/host"
bash tools/reproduce/isolated.sh wifi "$P" "$OUT/wifi"
~~~

各组的 `files/receipt.json` 记录核对值。宿主组含 10 项，Wi-Fi 组含 5 项。蓝牙直接编译本仓源码，使用 Go 1.25.0 和 `-trimpath -buildvcs=false -ldflags='-s -w -buildid='`，与本轮实机文件一致。

显示桥从上游源码编出链接用的生产端库。原来的已链接程序不参与新构建。构建器核对直接依赖、强符号和各个提供者的符号版本。临时链接依赖不作为设备上的运行库交付。

## FKI 与显示模块

分别设置 `GKI`（本机配套内核仓库）、`ACK_ROOT`（固定 ACK 5.10 构建工具目录）。内核输出须由本次导出生成。原始 Boot 仅提供设备的原有头部及 ramdisk。命令既不签名也不刷写。

~~~sh
export ACK_ROOT
JOBS=12 bash "$GKI/tools/reproduce-fki.sh" "$PWD" "$OUT/fki"
"$P/tools/python/bin/python3" -IB tools/reproduce/host/boot.py \
    "$P/android.img" "$OUT/fki/out/dist/Image" "$OUT/boot.img"
bash tools/reproduce/host/display-modules.sh --native "$OUT/fki" "$OUT/display"
~~~

显示模块还需要 LLVM 14。模块的历史版本字符串由 Kbuild 的发布元数据文件提供，目的是复现已测字节。它不表示当前检出有未提交的同名修改。编译路径只在私有挂载空间中出现。当前源码的摘要另存为 `source.sha256`。输出须逐个匹配固定的完整文件摘要。

默认只生成 DMA、Scanout、GPU 三个模块。示例中的 `--native` 同时从源码生成宿主 `xnu.ko`，只链接本轮内核及三个模块的符号表。访客的 `kc.bin` 是另一项输入。

已有 26B123 工作盘的 16 GiB 机型可按[独占内存构建说明](../../boot-menu/memory/exclusive/README.md#离线构建)生成新配对。使用内核仓的 `patches/rec-exclusive/build.sh`、本仓的 `display-modules.sh --exclusive` 和 `pair.py`。普通桌面包作为配对输入保留，替换的两个模块为 `xnu.ko` 与 `yudi_dma16.ko`。

## 独立装配 REC 数据

以下步骤只在需要独立重建时执行。先按上文构建本轮的宿主、Wi-Fi、FKI 与四个模块。`DEVICE` 指向配套的 macOS 橙狐设备仓。`WORK_DISK` 明确写成目标路径，如 `/data/local/tmp/yudi-test/work.img`。命令只生成该路径的文本行，不连接设备。`KC` 指向[本轮 KC 构建目录](../../gpu-native/launch/README.md#离线复现)，其中应有 `kc.bin`。

- `$P/runtime/ubuntu` 按原文件名放置 [Ubuntu ARM64 依赖表](runtime-ubuntu.json)中的 21 个发行包。使用 Ubuntu Ports 的 noble 与 resolute，过期版本可在 [Ubuntu 快照](https://snapshot.ubuntu.com/)按日期取回。`libexpat1` 来自 `20261212T000000Z` 的 noble-updates。另放 [lfdevs 的 Turnip 上游包](https://github.com/lfdevs/mesa-for-android-container/releases/tag/mesa-27.0.0-devel-20261025-r2) `mesa-for-android-container_27.0.0-devel-20261025-r2_debian_trixie_arm64.tar.gz`。构建器核对归档和库文件，仅读取对应的动态库。
- `$P/runtime/compiler` 按原文件名放置 [编译工具包清单](producer.sha256)中的 Ubuntu 发行包。amd64 来自 jammy，arm64 来自 noble。[生产端库构建器](producer.py)在临时目录解包，使用 QEMU 和 ARM64 GCC 13.3 编译固定 Anland 提交，不安装系统工具。链接显示桥用的临时库不可充当实装库。
- [脚本补丁](runtime-scripts.patch)只保留 `be90c1b` 中内存回收、无线地址和待连接启动脚本的三处源码变换。[ICD 配置](freedreno_icd.json)沿用 `6241b5d` 的相对库路径。无线客户端 `wpa_cli` 从锁定的上游源码编译。

~~~sh
export PATH="$P/tools/python/bin:/usr/bin:/bin"
python3 -IB tools/reproduce/host/shared.py \
    --private "$P" --ubuntu "$P/runtime/ubuntu" --compiler "$P/runtime/compiler" \
    --host "$OUT/host/files" --modules "$OUT/display" \
    --ramdisk "$DEVICE/macos/ramdisk.sha256" --work-disk "$WORK_DISK" \
    --output "$OUT/shared"
python3 -IB tools/gpu-native/launch/shared.py \
    --shared "$OUT/shared/files" --host "$OUT/host/files" \
    --wifi "$OUT/wifi/files" --modules "$OUT/display" \
    --firmware "$KC" --work-disk "$WORK_DISK" --output "$OUT/data"
~~~

两步均输出 `files/` 与 `receipt.json`。首步核对 55 项共享文件。次步按目标路径和权限装配 18 项原生组件。返回码 2 表示有缺项。72/72 是 `kit-4226137e145a7847` 的结果（55 + 17）。新增键盘盖脚本后，[开发清单](../../../manifests/native-components.json)共需 55 + 18 项。新 KC 配套和整包验收待完成。数据目录不含启动探针和基础信任材料，不能直接启动。
