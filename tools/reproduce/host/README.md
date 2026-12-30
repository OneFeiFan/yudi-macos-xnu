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

各组的 `files/receipt.json` 记录核对值。宿主组含 10 项，Wi-Fi 组含 5 项。实装蓝牙采用 Go 1.25.0 的原始编译参数，以 [版本差异](installed-bt.patch) 在临时目录生成实装对应的源码。开发树保留低速诊断入口。实装版不支持 `--slow-only`。

显示桥从上游源码编出链接用的生产端库。原来的已链接程序不参与新构建。构建器核对直接依赖、强符号和各个提供者的符号版本。临时链接依赖不作为设备上的运行库交付。

## FKI 与显示模块

分别设置 `GKI`（本机配套内核仓库）、`ACK_ROOT`（固定 ACK 5.10 构建工具目录）。内核输出须由本次导出生成。原始 Boot 仅提供设备的原有头部及 ramdisk。命令既不签名也不刷写。

~~~sh
export ACK_ROOT
JOBS=8 bash "$GKI/tools/reproduce-fki.sh" "$PWD" "$OUT/fki"
"$P/tools/python/bin/python3" -IB tools/reproduce/host/boot.py \
    "$P/android.img" "$OUT/fki/out/dist/Image" "$OUT/boot.img"
bash tools/reproduce/host/display-modules.sh "$OUT/fki" "$OUT/display"
~~~

显示模块还需要 LLVM 14。模块的历史版本字符串由 Kbuild 的发布元数据文件提供，目的是复现已测字节。它不表示当前检出有未提交的同名修改。编译路径只在私有挂载空间中出现。当前源码的摘要另存为 `source.sha256`。输出须逐个匹配固定的完整文件摘要。
