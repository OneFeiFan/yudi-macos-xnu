# yudi 实测与复现索引

**2026 年 12 月 20 日 · 小米 Pad 6 Max 14 · Android 16 · macOS 27.2**

安装桌面请从[安装指南](INSTALL.md)开始。下面的 OpenGL 代码供独立实验，普通安装仍选用 `legacy`。所有实机记录都来自已有配套开发环境和独立工作盘。glmark2 已连续完成 33 项，检测到软件回退。全新系统盘首次安装、新版 B13 连续压力验收和 glmark2 全程硬件跑分仍待完成。

## 按结果选源码

链接指向当时的源码组合。选择一行，在对应提交的源码目录内按该版本说明构建。同一行的命令、驱动、宿主库和内核应配套使用。较早的提交不含本页和新增的离线检查入口。

| 可复现范围 | 源码和操作 | 验收依据与限制 |
| --- | --- | --- |
| B13 备份副本安装、原地升级、停机后回退 | [688268e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/688268e6345e746e049bb5c411465898696ecf05) · [安装包构建记录](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/50527972505) · [安装步骤](B13-DELIVERY.md) | 已有 FKI 和 Anland 的实机通过。运行中回退遇到过关机崩溃。 |
| 关机、四核调度、按序交付和 M2V 批次 | [de14444](https://github.com/OneFeiFan/yudi-macos-xnu/tree/de144447a757a7d141cd7226a64cce33cc6d946b) · [批次检查](GPU-B13.md#m2v-绘制批次) | 关机修复后两次观察到关机期的栈快照请求被拒、APFS 卸载和正常退出。批次比对通过，变更后的浏览器和视频证据分两段采集，不能合算连续通过或帧率收益。 |
| B13 系统堆分配与显示模块分工 | [6c291df](https://github.com/OneFeiFan/yudi-macos-xnu/tree/6c291df34ae02303e458d990c0347a9600d0fb14) · [设备要求](B13-DELIVERY.md#新版-b13-的设备要求) | 在 Android 上运行 `video-group-check --system`，三份 27,672,576 字节缓冲同时持有并释放。该用例未覆盖视频解码、GPU 导入或新版模块整机验收。 |
| Freedreno 直连、系统 CGL 与可见窗口 | [c0ec62c](https://github.com/OneFeiFan/yudi-macos-xnu/tree/c0ec62c112d2d91521abb5aa3aeeed2dc47400b9) · [构建与像素检查](../tools/glmark-native/freedreno/README.md) | 两条路径的像素与 KGSL 记录见下文。窗口 `build:use-vbo=true:duration=25` 单项 594 帧，1,783 笔提交均完成。 |
| glmark2.app 和纹理采样 | [0a9de4e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/0a9de4e297a8c9afa27ccf81a289655645353def) · [应用构建](../tools/glmark-native/freedreno/README.md#macos-窗口应用) | 菜单可见，33 个默认条目、136 份素材通过校验。nearest、linear、mipmap 三项像素验证通过，各有 5、5、6 笔 GPU 提交完成。 |
| 高度贴图、桌面包复建、回退识别 | [929e26e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/929e26ee5e0902c6e229e36b2d9adedf81b20277) · [两份归档摘要](../tools/glmark-native/freedreno/desktop-20261220.sha256) | `bump:bump-render=height` 单帧验证通过，5 笔提交完成。窗口包与命令行包从干净源码复建一致。回退识别使用日志样例验证。 |
| glmark2 完整窗口运行 | [e1d75a9](https://github.com/OneFeiFan/yudi-macos-xnu/tree/e1d75a9b7a905d1c7fdbb7c8352922327999b535) · [实机记录与复现](GLMARK2-20261220.md) | 33 项连续完成，原始分数 29。第 19 项降至 5 FPS，第 21 项触发软件回退。 |

需要某次历史源码时，可以在本分支的完整检出中导出该提交。下面的例子只生成构建输入，保留现有工作区。

~~~bash
set -eo pipefail
rev=0a9de4e297a8c9afa27ccf81a289655645353def
dest=$(mktemp -d)
git archive "$rev" | tar xf - -C "$dest"
printf '源码目录 %s\n' "$dest"
~~~

## 不接平板的复现

[橙狐内独立启动](DUAL-BOOT-STUDY.md#在橙狐内独立启动)覆盖设备补丁、菜单、双缓冲原生消费者、B13 启动条件和停机交接。ARM64 静态显示端已编译，真实 Anland 生产端与消费者通过跨进程协议测试，KMS 和触摸使用模拟输入。2026-12-27 已完成整树构建。100 MiB 的 v4 Recovery 不带内核，设备树测试密钥验签、解包内容与 ZIP 一致性检查通过。尚未在平板验证启动、解密、真实显示与停机。

[跨进程采样用例](../tools/gpu-b13/direct/README.md#跨进程采样用例)将真实 Metal AIR 的顶点和片元程序用于 B13 双进程模型。软件 Vulkan 校验 4 帧共 10,988 个像素，覆盖 320 → 384 字节行距、偏心区域、同一帧两次采样共用一次上传，以及第五帧内容改变后的拒收。5 份缓冲按原文件身份交接并归还。保留[离线 SPIR-V 对照](../tools/gpu-b13/direct/README.md#片元纹理采样)。没有使用真机 IOSurface、ARM64 最终服务或 Adreno，此路径尚未替换桌面的 B13。

[同一通道多次绘制](../tools/gpu-b13/direct/README.md)用 3 条管线完成 6 次绘制、1 次实际提交和 1 次取消。72 个软件渲染像素和行尾填充符合预期。输入为离线生成的 SPIR-V。正常卸载软件驱动时泄漏检查报告 240 字节，保持驱动映射到进程结束时检查通过，归属未定。本轮交叉编译了 ARM64 C 解码器，尚未重链接完整服务端或接通真实跨进程 AIR 多绘制。上一轮 ELF 不含本次改动。

[橙狐一次性启动与宿主预检](DUAL-BOOT-STUDY.md#橙狐一次性启动实验)提供固定版本的菜单补丁、可选模块、离线用例和单文件 Android 编译检查。已用模拟系统服务和帧日志验证重启请求、分段预算、工作盘校验、单次消费和本次共享帧识别。未编译完整 recovery，未验证设备解锁与实际启动。

[双进程窗口交接](../tools/gpu-b13/direct/README.md#验证跨进程领取)沿用插件交接头文件和原 B13 授权。软件模型完成五次同一内存交接，四次输出正确，最后一次在代次不变时故意改动像素，接收方拒绝。13 份映射均解除。独立 ARM64 服务端已链接。真实 IOSurface、Adreno 呈现和完整桌面功能仍未验收。

[Turnip 直接录制实验](../tools/gpu-b13/direct/README.md)用 B13 客户端生成三角形列表，限定条件下共享环发布量从 144 降到 64 字节。可复现源端合并、拒绝路径和 ARM64 链接。保留 Mesa Vulkan 内部接口，尚无实机像素或帧率结论。

同一实验的 [Metal AIR 路径](../tools/gpu-b13/direct/README.md#metal-编译与跨进程交接)已用实际 AIR、B13 客户端和 CPU 软件 Vulkan 绘制验证。跨进程共享缓冲的 2,747 个 BGRA 像素、行尾和页尾均通过，丢失完成回执时禁止交接。ARM64 已链接 Turnip KGSL。实机 DMA-BUF、Apple metallib、IOSurface 和桌面接入仍待验证。

[B13 服务端绘制实验](../tools/gpu-b13/direct/README.md)使用现有共享环、客户端和 `server.c` 的绘制子集。两个进程的离线用例取消一次、完成两次，验证 6,178 个像素和行尾填充。完成后无待处理授权。软件驱动验证流程，ARM64 链接检查符号。未替换默认桌面。

[FKI 分段内存与 GPU 借页实验](FKI-EXTENTS.md)包含 8、12、16 GiB 模拟预算、地址空洞、B13 提交、围栏、异常退出和归还检查。运行 `python3 -B tests/test_fki_extents.py` 和 `python3 -B -m unittest discover -s tests -p test_candidate_binding.py -k paired_loan -k mixed_memory -k budget` 可复现离线用例。借页仅覆盖受限的页对齐缓冲，默认关闭。三档容量均未实机验收。

[实验安装包](FKI-EXTENTS.md#从-actions-构建配套实验包)从同一组选项生成模块、KC 材料与 B13 宿主。`python3 -B tests/test_fki_workflow.py` 检查参数传递和发布隔离。`python3 -B tests/test_fki_extents.py -k budget_to_loader` 把 27 组内存预算交给真实分配器，用模拟 FKI 测 162 次申请与归还。未在 GitHub 上触发本轮构建。

从本分支的 [Build public components](../.github/workflows/ci.yml) 下载同一次运行的 `yudi-source`，解压外层 ZIP。也可从干净 Git 提交运行[源码导出](SOURCE-RELEASE.md#从导出包构建)。以下命令从含 `SHA256SUMS` 的目录开始。使用 Ubuntu 24.04，安装工作流所列依赖，准备 Python 3、C/C++、Rust、patch 和 GNU 构建工具。

~~~bash
set -eu
sha256sum -c SHA256SUMS
work=$(mktemp -d)
tar xzf yudi-source.tar.gz -C "$work"
cd "$work"
python3 -B tools/build.py verify
python3 -B -m unittest discover -s tests -v
bash tools/gpu-b13/check.sh
bash tools/check-reproduction.sh
python3 -B tools/build.py components --output "$work/out"
~~~

- [离线检查](../tools/check-reproduction.sh)验证 B13 输入、[等待和提交归因](../tools/gpu-b13/ROUTE-COST.md)、软件回退提示以及三组内存内 DHCP 应答。等待候选只在模拟的已完成请求中少发一次 32 字节请求和 24 字节回复，桌面未启用。
- [双缓冲模型](../tools/glmark-native/freedreno/direct/README.md)核对四帧像素、行尾填充、归属和释放。16 + 16 字节指环上的每帧控制信息。实机直连窗口、IOSurface 导入和屏幕零拷贝均未验证。
- [模块状态](MAGISK.md)的 `version.sh --status` 已在设备上读取到共享单拷贝状态。WebUI、[启动时 DNS 选择与时区同步](DEVICE-KIT.md)仅做了脚本或模拟检查。访客联网默认关闭，时区同步需用户主动执行。看测试输出时单独记录 `skipped` 项。

## 在平板上区分两条 OpenGL 路径

先按[实验环境](../tools/glmark-native/freedreno/README.md#构建)准备固定版本的 Mesa、B13 运行库、配套开发固件和 SDK。归档不含 Apple 系统盘、SDK、开发固件或用户会话。先留好恢复套件，核对已加载的配套并启动[首故障采集](B13-DELIVERY.md)。每次都要保存对应的宿主日志、访客输出和 KGSL 事件。

1. **直连最小用例**。按[最小实验](../tools/glmark-native/freedreno/README.md#最小实验)运行 `./fd-client --mesh`。336 字节请求通过 XnuDrm v4 共享环到 EGLDevice 和 Freedreno，响应 32 字节。实机 FD725 上四个像素正确，6 笔 KGSL 提交完成，关闭后无残留 KGSL 句柄。该用例无需 Metal、M2V 或 Vulkan，只画离屏图元。
2. **系统 OpenGL**。按[实验性系统 OpenGL](../tools/glmark-native/freedreno/README.md#实验性系统-opengl)运行 `./cgl-legacy --apple-metal`。兼容模式经 AppleMetalOpenGLRenderer、XnuCpuMetal、M2V 和 Turnip 绘制。内外四个像素正确，7 笔 KGSL 提交完成。Core 配置仅验证了上下文创建。
3. **可见 glmark2**。兼容模式通过后，按[窗口构建](../tools/glmark-native/freedreno/README.md#构建-glmark2)和应用构建步骤生成两个压缩包。使用上游 2023.01 的场景和计分，附带本项目的 CGL 平台和深度帧缓冲适配。窗口每帧用 `glReadPixels` 读回并经 AppKit 显示。共享单拷贝只指桌面合成后的上屏段。

在当前源码根目录对照两份归档。`build` 需指向包含 `--window` 版命令行包和应用包的同一构建目录。

~~~bash
build="$PWD/out/fdgl/glmark-build"
s="$PWD/tools/glmark-native/freedreno"
(cd "$build" && sha256sum -c "$s/desktop-20261220.sha256")
tar xOf "$build/glmark2-app.tar.gz" glmark2.app/Contents/MacOS/glmark2 | sha256sum
~~~

实机应用主程序的 SHA-256 为 `4ec48f9309040702fa65e981a2b572eb201bc47872ddc5c25e1c7f91719de7d2`。使用其他工具链时另存摘要，再核对实际加载的版本。用桌面用户在已解包的命令行套件目录中选择所需单项。

~~~bash
./run-glmark2.sh window --validate -b texture:texture-filter=nearest
./run-glmark2.sh window --validate -b texture:texture-filter=linear
./run-glmark2.sh window --validate -b texture:texture-filter=mipmap
./run-glmark2.sh window --validate -b bump:bump-render=height
~~~

**未通过的场景**。`ideas` 的 M2V 片元翻译失败并报告软件回退。`shadow` 能显示阴影和地面，马身缺失。两项均不计入硬件通过结果。窗口帧数、部分场景和分段采集均不足以给出全套分数。
