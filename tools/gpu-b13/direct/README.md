# 用 B13 命令环直接录制 Turnip 绘制

独立实验。默认安装、升级、桌面均未启用。测试程序用静态 AIR 编译器和内置 Turnip 直接提交到 KGSL，仍使用 SPIR-V 与 Mesa 内部 Vulkan 接口。桌面继续使用 B13 的 M2V 运行时。

| 入口 | 输入和使用范围 | 当前证据 |
| --- | --- | --- |
| 无参数 | 固定 GLSL 位置和颜色，允许合并相邻绘制 | 仅验证固定绘制和命令编码 |
| `--air FILE` | Metal AIR 或同入口的 metallib，BGRA 单目标，保留原始顶点编号 | 实际 AIR 已编译并在 CPU Vulkan 驱动上绘制，独立 ARM64 命令未单独验收，受限服务端的实机记录另列 |
| `YUDI_TU_SERVER=1` | 从配套 B13 生成受限服务端，解码真实共享环和对象表 | 双会话五次交接、提前释放和取消已在软件模型验证。[独立硬件用例](#独立-kgsl-用例)通过，尚未接管桌面 |

## 受限 B13 服务端

[构建脚本](server.sh)取配套的 B13 文件，用[生成脚本](server-profile.py)裁剪 `server.c` 和 `gen_server.inc` 支持的操作。使用原有 hostcall、命令环、授权和回收路径。没有单独的命令转发进程。实验版在宿主端点返回后释放单个请求区，原 B13 源文件保持不变。

* [编译器入口](server-air.rs)接受客户端上传的库和函数名。函数持有库，管线在编译后持有可执行代码。服务端不预置用例的函数名或对象编号。
* [绘制入口](server-pass.inc)支持单层 BGRA8、清屏、同一通道多次三角形列表绘制、视口、裁剪和独立颜色与透明度混合，以及一个片元纹理和采样器。共享纹理之间可按矩形复制，也能在纹理与缓冲区之间双向复制。按实际行距处理边缘，一次提交包含一个渲染通道或一次复制。同一命令缓冲区的连续编码器可按下述条件共用这个通道。读写两端的授权都持有到围栏完成，未提交即取消则直接释放。sRGB 仅允许原始字节复制。双源混合、一般纹理采样、深度、索引绘制和多通道提交尚未接入。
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

ARM64 实验输出为 `out/tu-server-arm/yudi-tu-server`，检查的是 A7XX 绘制、复制、屏障、提交、授权、回收和依赖。只需检查配套 C 对象时可单独运行 `bash tools/gpu-b13/direct/server.sh out/tu-server-objects --arm64`。上述输出不替换默认桌面。跨应用可见性、实际内存归还与恢复仍须在设备上验收。

## 独立 KGSL 用例

带 `YUDI_TU_SERVER=1` 的 ARM64 构建还会生成 `kgsl-check`。[链接脚本](check-air-link.py)复用服务端的绘制对象、AIR 静态库和 Mesa，只用[测试入口](kgsl-test.c)换下宿主通信库。测试单独打开 KGSL 和系统 DMA heap，不接管桌面命令环。两个进程仍共享物理 GPU，设备重置可能影响桌面。

将 `kgsl-check`、`air/red.air`、`air/alv.air` 放在兼容的隔离测试目录。使用配套的 ARM64 glibc 加载器与库，先启动首故障采集，记录重置计数。只在可恢复的测试环境运行一次。

```sh
"$LD" --library-path "$LIB" ./kgsl-check red.air alv.air
```

要求两帧各自完成写入、采样两步，四次提交均完成，六次绘制，检查变更区域、行尾和缓冲释放。退出码须为 0，同时核对 KGSL 故障计数、系统日志和画面恢复。单独记录重置计数，它在空闲时也可能变化。遇到提交或等待失败，立即停载并保留记录，不自动重试。即使通过，也只证明单进程硬件绘制，尚未覆盖真实访客、共享环、跨进程 IOSurface 和桌面。

### 2026 年 12 月 29 日的 yudi 结果

首次提交在等待 GPU 完成时失败。固定版本的 Turnip 通过 16 位指针写入 32 位数组。GCC 优化后的代码将第一组顶点输出值错误地写成零。[修正补丁](turnip-vpc.patch)直接按 32 位打包两个 16 位字段，保留原编译选项，构建时只应用到实验版 Mesa。单独改变着色器对齐仍然失败，最终版本未包含该尝试。

Adreno 730 上核对了两帧，每帧的源图和采样结果各检查 2,747 个像素，行距 320 → 384 字节，行尾和页尾均正确。4 次提交、6 次绘制，两个 DMA-BUF 引用各归还一次，退出无残留。KGSL 全设备 `snapshot/faultcount` 保持 2，未见新增挂起。`reset_count` 从 2831 变成 2832，空闲时也观察到增长。桌面仍运行原 B13，共享显示继续出帧。这里只核对实验程序的两份缓冲引用，没有测量 FKI 系统总回收量或桌面帧率。

| ARM64 产物 | SHA-256 | 运行范围 |
| --- | --- | --- |
| `kgsl-check` | `49c4d453990cd4fa1ac781abacb2f370b88da1de1eb7308575054f06090ede5d` | 橙狐下单独运行 |
| `yudi-tu-server` | `33508f5f409e5b1c7618524709d785a7d592a5496e8a3f3eab3d7eabb98c81f3` | 仅完成构建与链接检查 |

在同一台 Linux 主机用 GCC 11.4.0，从独立导出的源码在新目录构建。两个可执行文件和两份 AIR 输入逐字节相同。中间静态库的 418 个成员中有 91 个名称变化，按顺序比较时 418 个成员的内容均相同。复现时请比较表中的最终产物，详见[不同输出路径](#核对不同输出路径)。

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

配套 XnuCpuMetal 的管线和通道描述符都声明 8 个颜色槽。模型从配套源码核对这个约定，模拟只有第 0 槽有效的单目标绘制。多目标、仅高位槽有效、初次 `Load`、重复清屏和切换目标仍会被拒绝。

两个编码器使用同一个命令缓冲区和同一张纹理。先 `Clear/Store`，再 `Load/Store`，中间没有可见的读写。服务端保留前一段的绘制引用和目标，重置管线、采样器、视口、裁剪及混合常量。第二段重新绑定资源，无需将中间图像写回再读入。两段仍有各自的命令，无法据此声称减少了跨系统请求。

读方通过配套 B13 命令环上传 [alv_levels](https://github.com/steelbrain/metal2vulkan/blob/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5/crates/metal2vulkan-validation/fixtures/public/engine/alv_levels.metal) 的 AIR。使用 `alv_rect` 和 `alv_implicit` 在两个相邻裁剪区采样，输入行距 320 字节，输出行距 384 字节。检查四个版本的内容和行尾，包含偏心矩形以识别上下翻转。第五个版本故意改动一个像素，领取必须被拒绝。

在软件驱动实际完成队列围栏后计数。写方完成 5 次提交，读方 4 次成功采样共 8 次绘制、4 次提交、4 次纹理上传、10,988 个像素。5 次交接均为原文件标识，第 5 帧拒领，双端没有残留授权。测试用三角形参考头在新输出目录生成，不依赖先前的 ARM64 构建。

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

## 其他构建方式

先在独立目录核对 glibc、可用 KGSL、DMA heap 和产物摘要。运行 `"$LD" --library-path "$LIB" "$EXE" --air red.air`。输入取 `out/tu-arm64/air/red.air`。需要 A730、围栏完成、像素和行尾正确、仅领取一次、最终 `0 pinned` 及零退出码。失败即停，不能将此程序安装为 `xm2v-hostcall`。

带有 Metal 工具链的 macOS 构建机可执行 `bash tools/gpu-b13/direct/guest-air.sh out/tu-guest`。脚本只对临时副本应用 [CLI 补丁](guest-air.patch)，生成 [MSL](surface.metal) 对应的 `surface.metallib`。脚本传入 `--prepare-only` 时仅生成配套源文件。用该库重复上面的独立命令，可分辨 AIR 与 Apple 容器差异。

在兼容的测试访客，执行 `YUDI_SURFACE_METALLIB="$PWD/surface.metallib" ./guest/cli/metal-surface --linked`。该 CLI 使用实际插件、两个进程、Mach 端口、IOSurface 和不同 seed，要求绿色清除底色被红、蓝两次绘制完整覆盖，跨代复用的读取纹理也必须更新。它仍由当前 B13 服务端处理，不能据此推断直连生效。在桌面核对真实产物、首故障采集和共享单拷贝后，再按[组合验收](../../../docs/DEVICE-20261212.md)执行。


## 验证跨进程领取

仅在隔离测试环境启用受限服务端的多会话模式 `YUDI_M2V_MULTI=1`。测试前核对实际加载的服务端与访客工具摘要。使用 Apple 工具链构建上述 CLI 后，在其输出目录运行下列命令。

```sh
YUDI_SURFACE_CLAIM=1 YUDI_SURFACE_METALLIB="$PWD/surface.metallib" ./guest/cli/metal-surface --linked
```

同时指定领取和着色器库时，每帧用两个连续编码器分别绘制左侧 24 列和右侧 43 列。首帧左红右蓝，次帧互换，绿色清除底色不应残留。写方每帧只提交一次并释放纹理。读方先通过 Mach 端口取得 IOSurface，再由[仅链接进 CLI 的读回用例](guest-reader.mm)调用原插件的领取逻辑。逐行检查 GPU 复制的像素与行尾，核对 seed 未被读取改变。未收到授权、版本错位或像素错误均失败，不能靠重新分配本地镜像通过。应取得两次 `metal-surface claimed` 和匹配的宿主转交记录。该模式不更改已安装的插件或 WindowServer 身份判断。补丁已在配套源码重放，在 Linux 上独立编译读回比对函数，通过 12 个正确输入，拒绝 72 个单字节损坏输入。独立 arm64 CLI 的实机结果见下节。原生 arm64e 系统插件未切换。

## 橙狐下的双进程实机用例

只有实验程序的 OPEN 带 `0x59540004`。普通 B13 的 `0x59440004` 保持原样。[选择逻辑](tu-worker.h)在原来的渲染子进程读取第一条命令，不移动环的读指针。遇到实验版本，再用宿主配置中的固定路径执行 Turnip，沿用进程号、命令环和授权套接字。未识别的 OPEN 版本直接报错。桌面仍由 B13 和 M2V 渲染。

### 构建和安装

先按上文生成 ARM64 服务端。下面的 `PREPARED` 是已核对的本机橙狐完整运行包目录，包含 `candidate.conf`、整包归档和三份配套脚本。不能用增量包代替它。`SDK` 指向本地 MacOSX26.1.sdk。还需要 Linux ARM64 交叉 GCC、Clang 和 LLD 21。当前实验只接受 [脚本中列出的 B13 配套版本](session-kit.py)。

```sh
set -eu
s=tools/gpu-b13/direct
arm=out/tu-server-arm
dst=out/tu-session
mkdir -m 700 "$dst"
revision=$(sed -n 's/^revision=//p' "$PREPARED/candidate.conf")
mkdir "$dst/base"
tar -xzf "$PREPARED/$revision.tar.gz" -C "$dst/base" ./lib/libxnu_m2v.so
bash "$s/paired-host.sh" "$dst/host" "$dst/base/lib"
bash "$s/ring-check.sh" "$arm" "$dst/host" "$dst/hw"
bash "$s/guest-cross.sh" "$dst/guest" "$SDK" "$arm/air/red.air"
(cd "$dst/guest/cli" && tar --format=ustar --owner=0 --group=0 --mtime=@0 \
  -cf - metal-surface red.air SHA256SUMS | gzip -n -6 > ../../probe.tgz)
python3 -B "$s/session-kit.py" "$PREPARED" "$dst/host/xm2v-hostcall" \
  "$arm/yudi-tu-server" "$dst/session"
sh "$dst/session/recovery.sh" check
sha256sum "$dst/probe.tgz" "$s/rec-probe.sh"
```

* 先在平板的独立临时目录验证 `hw/SHA256SUMS`。令 `LIB` 指向原配套运行包的 `lib`，进入 `hw`，在有 KGSL 和系统 DMA heap 的环境运行以下命令。它使用独立环，不能证明 macOS 已接通。

```sh
export YUDI_M2V_LD="$LIB/ld-linux-aarch64.so.1" YUDI_M2V_LIB="$LIB"
export YUDI_TEST_HOST="$PWD/xm2v-hostcall" YUDI_TU_WORKER="$PWD/yudi-tu-server"
export MESA_SHADER_CACHE_DISABLE=true XDG_RUNTIME_DIR="$PWD" HOME="$PWD" YUDI_M2V_TRACE=1
"$YUDI_M2V_LD" --library-path "$LIB" ./check red.air
```

* 仅在已正常停机并释放工作盘后，将 `session` 传入橙狐私有临时目录。核对原选项和整包摘要，依次运行 `sh recovery.sh check`、`sh recovery.sh stage`、`sh recovery.sh select`、`sh /system/bin/yudi-recovery.sh check`。预检失败就停止。原运行包原地保留。若要恢复，在停机后从本次增量包目录执行 `sh recovery.sh restore`，核对恢复的原启动项。
* 从橙狐菜单普通启动，核对 `.recovery-result` 内的 `launcher_sha256`、`session`、`status=presented` 及宿主进程实际加载路径。把 `rec-probe.sh` 和 `probe.tgz` 放入同一私有临时目录，核对摘要后运行 `sh rec-probe.sh LAUNCHER_SHA SESSION PROBE_TGZ_SHA`。三个位置分别填本次预期的启动器摘要、会话标识和压缩包摘要。脚本通过现有控制台传输，用回执限速，核对压缩包和两个文件的 SHA-256，并执行 `codesign --verify --strict`。检查失败不会运行程序。
* `guest-cross.sh` 把真实 XnuCpuMetal 实现链接到独立 arm64 命令行程序，不安装 arm64e 系统插件。红色 AIR 配合混合生成黑色，两帧左右互换。写方通过 Metal 命令缓冲写入 67 × 41 的 BGRA 窗口。读方持有同一 IOSurface 的 Mach 端口。需分别证明 CPU 像素可见、版本正确、GPU 确实领取原缓冲并读回两帧，最后对照宿主释放记录。拒绝用新镜像替代领取。
* 仅在该路径支持桌面需要的命令并由 WindowServer 实际加载后，才能进入[完整组合验收](../../../docs/DEVICE-20261212.md)。独立程序的结果不代表桌面帧率或共享单拷贝已通过。

### 2026 年 12 月 29 日实机记录

* Linux 双进程模型通过。普通 OPEN 不被消费，两条实验环分别进入对应子进程。四帧 10,988 像素通过，第五次刻意修改内容后被拒绝。
* 平板独立环通过。真实 KGSL 绘制两帧，行距 320 和 384 字节，共 6,178 像素及行尾正确。取消的命令没有改写输出。三份 DMA-BUF 均归还，KGSL 故障计数保持 2。该测试没有经过访客内核。
* 橙狐运行包 `4aa986db` → `1c1a813d`。复用了 78 个原文件，增量含两个程序、宿主启动脚本、校验清单和入口脚本。正常关机后，原工作盘的干净文件页由 [release-idle](../../boot-menu/memory/release-idle.c) 归还。新进程首次出帧，普通桌面仍使用原 B13 路径。
* 真实访客初次运行时，首帧的 CPU 像素已正确，GPU 领取失败。读端与写端插件各自包含交接头文件。链接器合并了同名的 `XcmWindowRecord::matches`，读端查询了写端的设备代次，触发受限服务端拒绝。把读端类型限制在本翻译单元，并检查读端目标文件不再导出可合并符号。只重编独立客户端，未更换系统库或重启。
* 修正后的独立程序 `06d62c74`、宿主 `bf224214`、Turnip 工作进程 `535a934d` 经实机验证。两个进程观察到同一 IOSurface，seed 从 1 到 2 再到 3。两帧各 2,747 像素，CPU、GPU 读回与行尾检查全部通过。六笔数据映射均匹配解除，两个工作进程没有报告渲染错误，KGSL 故障计数保持 2。读端排空后保留数为 0。写端依靠进程退出清理，缺少长期存活时的最终保留数。原桌面仍通过共享路径出帧，宿主上传为 0。桌面直连、性能及组合压力均未验收。

### 干净导出复现

使用同一版 GCC、LLVM 21、SDK 和已锁定的 Mesa、AIR 输入，在不同路径从主仓导出重建。实测的宿主、Turnip、修复版客户端与红色 AIR 的 SHA-256 分别以 `bf224214`、`535a934d`、`06d62c74` 和 `d280555b` 开头，逐字节一致。运行包标识来自启动脚本摘要，重建版固定了外层 gzip 时间戳，解包内容与已装版本一致。原独立环测试工具 `f4f83a78` 的断言带有绝对路径，现使用 `-fmacro-prefix-map`。这个工具未装入桌面包。

### 索引绘制实机记录

2026 年 12 月 29 日的实验工作进程 `5c530ba4` 增加三角形列表的 16 位和 32 位索引绘制。沿用原来的 B13 指令和 DMA-BUF。按授权的实际长度校验类型、偏移对齐和可读范围。命令在编码结束之前只保留引用，提交时每个不同的索引缓冲只导入一次。切换索引宽度时重新绑定，偏移直接换算为 firstIndex，索引不在 CPU 上展开。围栏完成后释放导入，取消时无需导入。

使用上文 `ring-check.sh` 输出的 `check` 及配套程序，先执行软件模型，再在独立目录运行平板命令。一次取消应保留全部哨兵。两帧分别为 67 × 41、73 × 47，行距 320、384 字节。每帧在同一缓冲的不同偏移连续绘制三次，中间 11 列使用退化三角形保留绿色，右侧使用 32 位反序索引和负顶点基址。忽略索引、错用行距、提前释放或覆盖行尾都会失败。

两帧共 6,178 像素及填充在软件模型和真实 Adreno 730 上均通过。实机测试程序 `5746f412`，配套宿主 `bf224214`，共享环 68 条命令、9,608 字节、17 次应答，失败为 0。六份 DMA-BUF 全部释放，退出前保留数为 0。KGSL 故障计数 2 → 2，reset_count 3062 → 3063，未据此推断挂起。

本次只在独立测试进程加载新工作进程。打包的 `969bf5bb` 使用与上文相同的 `4aa986db` 完整基包，未在平板选择。实机运行包仍是 `1c1a813d`。这项测试不经过 macOS 的 WindowServer，没有验证桌面专用的顶点和片元资源、其他图元类型、间接绘制或完整压力负载。

### 桌面命令缺口

[命令摘要](desktop-ops-1229.tsv)来自本次普通桌面的 25 个 B13 会话，排除 4 个实验客户端。对每个 PID 的每种操作取已观察到的最大累计值，再按名称相加。仅包含名称、分类和次数。以下命令用同一版本生成的操作表和解码分支比对，无需再启动设备。

```sh
python3 -B "$s/profile-gap.py" "$dst/host" "$arm" "$s/desktop-ops-1229.tsv"
```

| 类型 | 结果 | 限制 |
| --- | --- | --- |
| 本地查询 | 5 种，28,970 次 | 未发往宿主，不计入传输 |
| 绘制 | 12 种中 4 种缺少显式分支，共 53,387 次 | 含顶点缓冲绑定 26,122、片元缓冲绑定 21,527、深度模板状态 3,549 和模板参考值 2,189 |
| 请求 | 18 种中 8 种缺少显式分支，共 598 次 | 包括带描述符的函数创建 336 和计算管线创建 185 |

同一操作表中，原服务端有 165 个显式分支，受限服务端在索引绘制接入前有 48 个，当前源码有 49 个。已有记录中 14,015 次索引绘制现在有对应的显式分支，具体桌面参数仍待验证。`case` 仅表示存在显式处理分支，`missing` 表示未找到相应分支，`review` 需人工核对映射。次数不能折算成帧耗时或跨系统往返次数。桌面覆盖还要检查紧凑命令、资源生命周期、着色器参数和支持的格式。
