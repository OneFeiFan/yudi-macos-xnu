# 用 B13 命令环直接录制 Turnip 绘制

独立实验。默认安装、升级、桌面均未启用。以下三种入口分别构建。

| 入口 | 输入和使用范围 | 离线证据 |
| --- | --- | --- |
| 无参数 | 固定 GLSL 位置和颜色，允许合并相邻绘制 | 上一轮已验证 B13 编码，未在设备上画图 |
| `--air FILE` | Metal AIR 或同入口的 metallib，BGRA 单目标，保留原始顶点编号 | 实际 AIR 已编译并在 CPU Vulkan 驱动上绘制，ARM64 已链接，未进行 KGSL 验收 |
| `YUDI_TU_SERVER=1` | 从配套 B13 生成受限服务端，解码真实共享环和对象表 | 双会话五次交接、提前释放和取消已在软件模型验证，实机待验 |

## 受限 B13 服务端

[构建脚本](server.sh)取配套的 B13 文件，用[生成脚本](server-profile.py)裁剪 `server.c` 和 `gen_server.inc` 支持的操作。使用原有 hostcall、命令环、授权和回收路径。没有单独的命令转发进程。实验版在宿主端点返回后释放单个请求区，原 B13 源文件保持不变。

* [编译器入口](server-air.rs)接受客户端上传的库和函数名。函数持有库，管线在编译后持有可执行代码。服务端不预置用例的函数名或对象编号。
* [绘制入口](server-pass.inc)支持单层 BGRA8、清屏、同一通道多次三角形列表绘制、视口、裁剪和独立颜色与透明度混合，以及一个片元纹理和采样器。共享纹理之间可按矩形复制，也能在纹理与缓冲区之间双向复制。按实际行距处理边缘，一次提交包含一个渲染通道或一次复制。读写两端的授权都持有到围栏完成，未提交即取消则直接释放。sRGB 仅允许原始字节复制。双源混合、一般纹理采样、深度、索引绘制和多通道提交尚未接入。
* ARM64 复用同一 Turnip 设备、命令池和围栏，直接调用 `tu_CmdCopyBuffer2<A7XX>`，不为复制额外创建颜色附件。源和目标分别按读取、写入权限交还外部队列。状态不明时退出工作进程，不发布完成。测试中的显式读回独立于桌面上屏。
* [单进程客户端](server-test.c)加载配套 `libxnu_m2v_remote.so`。测试取消后内容不变、提前释放纹理和管线、67×41 与 73×47 两次输出以及行尾哨兵。
* [双会话测试](surface-pair.py)沿用配套 XnuDrm 描述符转交测试。两个客户端各有独立渲染进程。原插件的 `XcmWindowPublication` 在最后一个写方引用释放时发布属性，`xcmConsumeWindow` 在读锁下核对 seed、恢复代次、布局和像素。所有渲染进程通过共享环的 `facts.generation` 读取同一宿主端点的启动代次。端点重启不沿用旧代次，出错不原地重放命令。
* [Linux 模型](surface-test.cc)只替代操作系统的 IOSurface 存储、锁和 CF 属性接口。设备侧 DMA-BUF 和 KGSL 在本机用 memfd 和 lavapipe 代替。检查五次交接的文件标识均与写方相同、四个合格目标内容正确、旧状态和重复领取被拒绝。第五次保留相同 seed 故意改变一个像素，读取必须失败。两端要求 `retained=0`、`pending=0 dead=0 deferred=0`、`renderer_error=0`。模型开启 ASan、UBSan 与退出时泄漏检查。它不能证明真实跨应用可见性、硬件加速或设备归还页数。

沿用下文构建工具和缓存。每次使用新输出目录，在仓库根目录执行。

```sh
s=tools/gpu-b13/direct
YUDI_TU_SERVER=1 bash "$s/build.sh" out/tu-server-arm "$PWD/out/mesa-cache"
YUDI_TU_SERVER=1 bash "$s/air.sh" out/tu-server-native "$PWD/out/mesa-cache" --library
bash "$s/server.sh" out/tu-server-test --model out/tu-server-native out/tu-server-arm/mesa
```

ARM64 实验输出为 `out/tu-server-arm/yudi-tu-server`，检查的是 A7XX 绘制、复制、屏障、提交、授权、回收和依赖。只需检查配套 C 对象时可单独运行 `bash tools/gpu-b13/direct/server.sh out/tu-server-objects --arm64`。上述输出不替换默认桌面。设备上线后还需验证硬件、跨应用可见性、实际内存归还与恢复。

## 同一通道内的多次绘制

桌面插件可在两次 `drawPrimitives` 之间换管线、混合常量、视口或裁剪框。直连端按顺序保存各次绘制有效的状态和管线引用，不改动顶点和实例编号。提交时复用同一颜色附件，在一次渲染通道内按序录制，只有变化的状态才重新绑定。整个通道共用一次输出复制、一次队列提交和一把围栏。取消时直接归还引用。写掩码按 Metal 的红色高位、透明度低位转换，不能把 Metal 数值原样传给 Vulkan。

轻量离线用例需要 glslangValidator、Vulkan 头文件、lavapipe、C++17、Python 3 和 GCC 的 ASan、UBSan。第二个参数指向含 `include/vulkan/vulkan.h` 的目录，默认 `/usr`。使用已有 Mesa 源码头文件即可。

```sh
nice -n 12 bash tools/gpu-b13/direct/composite.sh out/tu-layers out/tu-server-arm/mesa
```

[像素对照](composite-test.cc)直接传入离线生成的 SPIR-V，复用服务端管线、录制和授权释放函数。它覆盖一轮取消和一轮提交，6 次绘制、3 条管线、72 个 BGRA 像素，颜色量化容差为 1。检查提前释放、混合、裁剪、写掩码、行尾与页尾。为让退出时的泄漏检查保留驱动全局引用，仅测试进程保留已加载的 CPU ICD 映射。原样卸载该驱动时，本机 LSan 曾报告 240 字节来源已卸载的分配，尚无证据将其归因于 GPU 对象。

这组用例不重新构建 Rust 或 Mesa，没有覆盖从 Metal 编译或跨进程传输本组绘制命令。上一版 ARM64 可执行文件不含本组改动。上线前仍须构建并核对新 ELF、实测完整链路。

## 片元纹理采样

服务端沿用原 B13 的纹理、采样器和共享授权。编译器从片元阶段的组合描述符取得两个 Metal 槽号，只接受 set 0、binding 0 的一个运行时采样器和一张归一化坐标、浮点采样的二维颜色纹理。每次绘制保存当时绑定的引用，支持最近邻和线性过滤。缺少绑定、读写同一目标、深度比较、整数与数组纹理等均不支持。

同一通道内每个不同的输入纹理对象只上传一次，复用其图像视图。Turnip 使用 `tu_CmdCopyBufferToImage2<A7XX>` 从授权缓冲区复制到私有图像，随后录制采样绘制。围栏完成后释放描述符、图像和授权，下一次提交重新读取输入。每次提交仍有输入复制，输出仍复制一次，尚未证实实机共享单拷贝。

沿用上一节的离线环境。

```sh
nice -n 12 bash tools/gpu-b13/direct/composite.sh out/tu-sample out/tu-server-arm/mesa --sample
```

[采样用例](sample-test.cc)使用测试 SPIR-V，指定槽号 3 和 5。取消一次后，分两次提交 8 次绘制，两张纹理共上传 4 次。校验切换采样器、下一帧输入变化、64 个像素、行尾和授权回收。这里使用 CPU 驱动。此用例只覆盖显式槽号，真实 AIR 的反射和跨进程交接见下一节。

## 跨进程采样用例

保持当前构建输入，单独运行下列模型。`--model-minimal` 只生成本机测试需要的静态库和 AIR，不编译 Mesa。最后一个参数指向已有的 Mesa 源码目录。需要下文的 Rust 夜版、LLVM 21 和上一节的 CPU Vulkan 环境。

```sh
s=tools/gpu-b13/direct
nice -n 19 bash "$s/air.sh" out/tu-pair-air "$PWD/out/mesa-cache" --model-minimal
LP_NUM_THREADS=1 nice -n 19 bash "$s/server.sh" out/tu-pair-test --sample-pair out/tu-pair-air out/tu-server-arm/mesa
```

读方通过配套 B13 命令环上传 [alv_levels](https://github.com/steelbrain/metal2vulkan/blob/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5/crates/metal2vulkan-validation/fixtures/public/engine/alv_levels.metal) 的 AIR。使用 `alv_rect` 和 `alv_implicit` 在两个相邻裁剪区采样，输入行距 320 字节，输出行距 384 字节。检查四个版本的内容和行尾，包含偏心矩形以识别上下翻转。第五个版本故意改动一个像素，领取必须被拒绝。

验证结果覆盖 4 次成功采样，共 8 次绘制、4 次纹理上传、10,988 个像素。5 次交接均为原文件标识，第 5 帧拒领，双端没有残留授权。测试用三角形参考头在新输出目录生成，不依赖先前的 ARM64 构建。

普通采样也会声明运行时依赖。直连端核对片元纹理与采样器槽号，只在条件与默认着色器变体匹配时接受。归一化坐标、普通加权过滤、非三次过滤和单次各向异性对应四个采样器条件。二维线性 BGRA8 的浮点采样无需额外 sRGB 解码或跨数值类型重解释，对应另外两个纹理条件。其他依赖仍会拒绝。

两个进程共享 Linux 模型，窗口属性、内存和 GPU 仍由本机替代。此处不验证真实 macOS IOSurface、ARM64 服务端、KGSL 或设备吞吐量。

## Metal 编译与跨进程交接

* [编译入口](air.rs)静态使用 [metal2vulkan 的两个编译库](https://github.com/steelbrain/metal2vulkan/tree/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5/crates)，版本和 SHA-256 在 [air.sh](air.sh)。使用主仓已有的四份 device 覆盖文件和 [Cargo 锁](air.lock)。无 `metal2vulkan-runtime`、动态 Vulkan Loader、外部 ICD 或额外服务。保留 SPIR-V、Mesa Vulkan 内部接口、Turnip 和 KGSL。
* 实际使用的 [Metal 样例](https://github.com/steelbrain/metal2vulkan/blob/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5/crates/metal2vulkan-validation/fixtures/public/engine/cfb_depth_never.metal)来自该版本的公开验证集。用 LLVM 21 重装其 Metal 编译器输出的 AIR 文本。`Library::parse` 也接收 metallib。WSL 没有运行 Apple 的 MSL 编译器或验证 Apple 生成的 metallib。编译配置 `vk12-floor` 只用于简单着色器，未从 A730 探测全部功能。独立样例不接受描述符，服务端还可接受上节的组合描述符。两者都不接受额外顶点布局和推送常量。除服务端明确识别的采样条件外，其他运行时依赖均拒绝。显式函数常量、一般纹理采样、深度和多目标尚未接入。
* [ARM64 绘制](xr_pass.cc)在管线创建成功后应答，随即丢弃着色器模块和 AIR 输入。管线可独占复用，同一时刻只允许一笔绘制。每次导入原 B13 授予的 DMA-BUF 的副本描述符，核对 16 KiB 对齐容量与内存类型。绘制到私有颜色附件，按实际行距复制一次到共享输出。围栏完成后销毁导入并关闭授权引用。提交或完成状态不明时退出独立工作进程，不发回执。没有 CPU 整面回写。此处的单次复制只描述实验的输出命令，桌面共享单拷贝有待实测。
* [用例](air-pass.inc)用真实 B13 客户端写入 v4 环，受限接收端按顺序检查建库、两个函数、单管线和一次三顶点绘制。只接受 `cfb_dn_full` 与 `cfb_dn_red_early` 组合，未启用压缩绘制或合并。复用 `xr_maps_take_fd`、原授权 socket、`xr_surface_publish`、`xr_maps_retired` 和 `XR_SURFACE_MAP`。两个 Linux 进程、两个映射会话。代际键、槽和物理地址转换由用例模拟，不向内核提交模拟范围。只在确认绘制完成后才开放 250 ms 的一次性交接窗口。旧代、原所有者、重复领取和缺失回执均不能取走原页。
* 这尚未把独立接收端挂到桌面 `server.c`。普通应用继续走 B13。原有 IOSurface 锁、seed、窗口权限、像素校验和 FKI 还页要求不变。这里的 `pinned=0` 只计窗口转交表，不能代表系统或 GPU 的全部物理页均已回收。

## 固定颜色对照

[一加的 TurnipMetal](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/8ba1bacd308cd8c9f370867ffa0f331450a854c4/docs/METAL.md)把 Turnip 当作库。参考其[设备初始化](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/8ba1bacd308cd8c9f370867ffa0f331450a854c4/userland/metal/backend/device.cc)与[命令录制](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/8ba1bacd308cd8c9f370867ffa0f331450a854c4/userland/metal/backend/record.cc)的分工。yudi 目标为 Adreno 730，复用 Linux KGSL。没有移入一加的 A8xx 内核、私有队列或寄存器代码。

1. [源端](client.patch)只在实验构建副本中修改 `xr_flush`。客户端按原样生成 B13 v4 紧凑记录。只有完整、未发布、同一管线、单顶点流、单实例、相邻三角形列表且着色器与内置编号无关的批次才可改写。合并后仍是同一格式。没有增加传输协议、守护进程或运行库。常规桌面未获得这项能力。
2. [选择代码](select.h)复用原环、序号、已发布范围和现有操作码。已知测试管线使用两个浮点位置和四个归一化颜色字节。对照为三个 40 字节组合记录，加 16 字节绑定管线和 8 字节结束。合并后发布 64 字节。最初 144 字节仍会写入未发布区，节省的是发布量与后续录制，不能当作消除了 80 字节的 CPU 写入。校验会扫描该前缀，耗时还需测量。
3. [录制和读回](xr_pass.cc)将 Turnip 编入可执行文件，直接调用 `tu_CmdBindVertexBuffers2` 和 `tu_CmdDraw<A7XX>`。同步和读回直接用 `tu_CmdPipelineBarrier2` 与 `tu_CmdCopyImageToBuffer2<A7XX>`，以 `vk_common_QueueSubmit2` 进入原队列，省掉旧格式转换。没有加载外部 M2V、Vulkan Loader 或动态 ICD。仍使用 Mesa Vulkan 运行时、Vk 数据结构、设备分发表及 SPIR-V。客户端保留 `xm2v_*` 名称以沿用共享环 ABI。固定管线的两段 GLSL 仅用于对照。
4. 在 GPU 上对照原始三次绘制与一次合并绘制。各自提交并等待完成，先核对三个中心点和背景，再比较 96 × 64 RGBA 全图。两次使用自有离屏资源。异常时停止，无第二条后端重放。合同之外的批次在实验里拒绝执行，原始字节和消费位置不变。

## 离线构建

从仓库根目录执行。复用 [Freedreno 的固定依赖](../../glmark-native/freedreno/build-mesa.sh)和 Debian arm64 交叉编译环境。Mesa 固定在 [c49a072](https://github.com/lfdevs/mesa-for-android-container/tree/c49a0725df902d3da44a3e31a6fdc9cfba74a66b)，与常规 B13 发布包内的预编译驱动分别管理。需 Linux、GCC、ASan、UBSan、aarch64-linux-gnu 版 GCC/G++ 和 binutils、Meson、Ninja、pkg-config、Python 3 和 Mesa 构建依赖。使用 12.2 或更新且支持 `--no-link` 的 glslangValidator。还需 Rust nightly-2026-11-24 及 rust-src、llvm-as-21、spirv-val、libvulkan.so.1 和支持外部主机指针的 Mesa lavapipe。本轮使用 Meson 1.12.1 和 glslang 16.7.0。若系统自带的版本过旧，请在执行上面的服务端构建或下面的离线构建前指定完整路径。脚本先检查工具，再解包和编译。

```sh
# 把第一项改成含 glslangValidator 的实际目录
export MESA_BUILD_PATH="/path/to/glslang/bin:$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin"
```

```sh
s=tools/gpu-b13/direct
bash "$s/wire.sh" out/tu-cpu
bash "$s/air.sh" out/tu-air "$PWD/out/mesa-cache"
JOBS=6 bash "$s/build.sh" out/tu-arm64 "$PWD/out/mesa-cache"
bash "$s/wire.sh" out/tu-pair --air out/tu-air out/tu-arm64/mesa
```

使用全新输出目录。依赖缓存可复用。可通过 `AIR_CACHE` 指定 ARM64 构建的编译器缓存，通过 `LVP_ICD` 选择软件驱动 JSON。预取 Rust 依赖后可设 `CARGO_NET_OFFLINE=true`。

1. `wire.sh` 无选项验证固定对照。`air.sh` 单独验证两个阶段的编译、SPIR-V 和拒绝路径。
2. `build.sh` 构建并检查 `build/src/freedreno/vulkan/yudi-tu-pass` 的实际分支和依赖。程序面向 glibc，不能由 Bionic 直接执行。独立授权用例的 XNU 槽是模型，ARM64 输出必须使用真实系统 DMA heap。
3. `wire.sh --air` 使用[测试专用替换](check-lvp.py)，将设备和内存导入换成软件 Vulkan 与共享 memfd，复用管线、绘制、复制、行距和等待代码。ARM64 不链接这个替换。成功时验证 67 × 41 个 BGRA 像素、320 字节行距、交接前的哨兵、交接后的零填充和同一底层文件。第二个用例在围栏后、回执前强制工作进程退出。两个用例均要求最终无待领取引用。

## 核对不同输出路径

[编译脚本](air.sh)沿用 B13 的 Cargo `trim-paths=all`。只给 rustc 传含绝对目录的 `--remap-path-prefix` 可能改变路径依赖的标识。归档成员名称可能仍随构建位置改变，验收比较最终可执行文件。

在同一台 Linux 构建机使用同一工具链。先按上面的服务端步骤构建 `out/tu-server-arm`，再单独编译另一份 AIR。以下命令固定同一批 Mesa 和 C 对象，只替换静态库。对两次链接的文件逐字节比较，原产物保持不动。

```sh
s=tools/gpu-b13/direct
YUDI_TU_SERVER=1 bash "$s/air.sh" out/other-path "$PWD/out/mesa-cache" --arm64
python3 -B "$s/check-air-link.py" out/tu-server-arm \
    out/tu-server-arm/air out/other-path out/tu-link-check
cmp out/tu-server-arm/yudi-tu-server out/tu-link-check/link-0
```

## 设备上线后

先在独立目录核对 glibc、可用 KGSL、DMA heap 和产物摘要。运行 `"$LD" --library-path "$LIB" "$EXE" --air red.air`。输入取 `out/tu-arm64/air/red.air`。需要 A730、围栏完成、像素和行尾正确、仅领取一次、最终 `0 pinned` 及零退出码。失败即停，不能将此程序安装为 `xm2v-hostcall`。

带有 Metal 工具链的 macOS 构建机可执行 `bash tools/gpu-b13/direct/guest-air.sh out/tu-guest`。脚本只对临时副本应用 [CLI 补丁](guest-air.patch)，生成 [MSL](surface.metal) 对应的 `surface.metallib`。脚本传入 `--prepare-only` 时仅生成配套源文件。用该库重复上面的独立命令，可分辨 AIR 与 Apple 容器差异。

在兼容的测试访客，执行 `YUDI_SURFACE_METALLIB="$PWD/surface.metallib" ./guest/cli/metal-surface --linked`。该 CLI 使用实际插件、两个进程、Mach 端口、IOSurface 和不同 seed，要求绿色清除底色被红、蓝两次绘制完整覆盖，跨代复用的读取纹理也必须更新。它仍由当前 B13 服务端处理，不能据此推断直连生效。在桌面核对真实产物、首故障采集和共享单拷贝后，再按[组合验收](../../../docs/DEVICE-20261212.md)执行。


## 验证跨进程领取

仅在隔离测试环境启用受限服务端的多会话模式 `YUDI_M2V_MULTI=1`。测试前核对实际加载的服务端与访客工具摘要。使用 Apple 工具链构建上述 CLI 后，在其输出目录运行下列命令。

```sh
YUDI_SURFACE_CLAIM=1 YUDI_SURFACE_METALLIB="$PWD/surface.metallib" ./guest/cli/metal-surface --linked
```

该模式每帧释放写方纹理。读方先通过 Mach 端口取得 IOSurface，再由[仅链接进 CLI 的读回用例](guest-reader.mm)调用原插件的领取逻辑。逐行检查 GPU 复制的像素与行尾，核对 seed 未被读取改变。未收到授权、版本错位或像素错误均失败，不能靠重新分配本地镜像通过。应取得两次 `metal-surface claimed` 和匹配的宿主转交记录。该模式不更改已安装的插件或 WindowServer 身份判断，尚未用 Apple SDK 构建或在平板运行。
