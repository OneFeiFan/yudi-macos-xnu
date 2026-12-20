# 在 yudi 上验证 Freedreno 和系统 OpenGL

**直连最小用例和系统 CGL 兼容模式的硬件绘制均已通过。** 两条路径不同，完整的桌面 GL 兼容性仍在验证。这是独立实验，不随 B13 的桌面安装包默认启用。

| 入口 | 12 月 20 日的实机结果 |
| --- | --- |
| `fd-client` → XnuDrm 共享环 → 原宿主工作进程 → EGLDevice → Gallium Freedreno → KGSL | 真实访客已验证 32 字节颜色请求和 336 字节着色器加顶点请求，均只接收 32 字节。两次绘制的 4 个像素正确，同一 KGSL 上下文的 6 次提交全部完成，关闭后进程内 KGSL 句柄为 0。 |
| 安卓 `fd-client-model` → 同一个工作进程入口 | 4 个像素正确，6 次提交全部完成。模型用 memfd 代替内核映射，可以排查宿主。 |
| 系统 OpenGL.framework → CGL → AppleMetalOpenGLRenderer → XnuCpuMetal | 兼容模式两次绘制的四个像素正确。同一客户端的 7 次 KGSL 提交均完成。Core 配置仅确认可以创建上下文。 |

`fd-client --mesh` 在访客生成两段 GLSL 150、六个顶点和两种颜色。进程号决定先画左侧还是右侧，片元着色器调整颜色通道。每次只读两个像素。实测同一工作进程的 KGSL 上下文 32 完成 6 次提交，两次输出分别为 `316d24ff / 0000ffff` 和 `0000ffff / d74113ff`，退出时 KGSL 句柄为 0。保留不带参数的旧颜色用例。`FD725` 是 Mesa 的驱动名，Android 驱动报告 Adreno 730。

`XR_FDGL_PROBE` 只在测试版宿主启用。复用现有客户端、v4 共享环、工作进程和关闭路径。宿主查看首条命令，普通 Metal OPEN 原样交给原解码器。直连绘制不经过 Metal、M2V、Vulkan 或 Zink，没有额外驻留进程和缓冲池。这里还没有通用 GL 指令分派、窗口呈现或 IOSurface 互操作，不能据此推断桌面帧率。

## 构建

在 Linux 源码根目录操作。需要 Python 3.12、curl、dpkg、Meson、Ninja、pkg-config、Mako、PyYAML、flex、bison、原生 C 编译器、EGL 和 OpenGL 开发头、AArch64 Linux GNU 交叉编译器与 Clang/LLD 21。实测使用 Meson 1.12.1、交叉 GCC 11 和 MacOSX26.1.sdk。`B13_LIB` 指向配套的 `libxnu_m2v.so` 目录，见[直接通信](../../../source/xnulinux/gpu/xnu-m2v-remote/README.md)。

```bash
s=tools/glmark-native/freedreno
export SDK=/path/to/MacOSX26.1.sdk
export B13_LIB=/path/to/paired/b13/lib
w="$PWD/out/fdgl"
JOBS=8 bash "$s/build-mesa.sh" "$w" "$PWD/out/fdgl-cache"
bash "$s/build.sh" "$w/kit" "$w/link" "$w/stage" "$B13_LIB"
(cd "$w/kit" && sha256sum -c SHA256SUMS && cd model && sha256sum -c sha256)
```

指定全新输出目录。下载缓存可重复使用。Mesa 固定到 [lfdevs c49a0725df](https://github.com/lfdevs/mesa-for-android-container/commit/c49a0725df902d3da44a3e31a6fdc9cfba74a66b)，包含 [#139](https://github.com/lfdevs/mesa-for-android-container/pull/139) 的 KGSL 属性、文件描述符识别和 EGLDevice 相关变动。这里只构建 Freedreno、KGSL、GBM、EGL 和桌面 GL，未启用 LLVM 和 Vulkan。原桌面的 Turnip 版本保持不变。

脚本核对源码、Debian trixie arm64 包和五个链接库的 SHA-256。`link/` 仅供链接和补充 GLVND。运行时还需要 B13 的完整 trixie 环境。构建前自检普通 OPEN 保留和九种无效请求被拒绝。

## 最小实验

只在独立的测试工作盘和可恢复的配对版本上运行。两个程序的原始输出、宿主记录和 KGSL 事件要分开保留。先按[首故障采集](../../../source/yudi-integration/diagnostics/arm-gpu-diagnostics.sh)确认会话、像素和各探针已出样，出现严重错误立即锁存并停载。

1. 模型可在 Android 独立目录运行 `sh model/run-model.sh "$TRIXIE_RUNTIME" "$B13_LIB"`。这两个参数使用设备侧绝对路径，首个目录需要完整 GLVND。把标准输出和错误合并保存到 `model.log`。
2. 默认从配套 B13 实验会话生成独立候选。`STATE` 包含 `session.json` 和对应的 `prepared/kit-*.tar.gz`。生成器校验原包，只替换宿主和所需库，保留原 KC、Metal 插件和桌面设置。它不传盘、不启动、不切换默认模块。
3. 用现有安装工具的 `stage-kit.sh` 暂存候选并校验套件。按原桌面会话的调度参数启动，核对实际宿主路径和哈希。在访客的普通图形用户会话运行 `./fd-client --mesh`，输出后附 `echo "done=$?"`。退出 32 表示宿主不支持该命令，未发送绘制。保留该客户端从 OPEN 到关闭的完整宿主片段和对应的 KGSL 轨迹。

```bash
python3 -B "$s/prepare-trial.py" "$STATE" "$w/kit" "$w/link" "$w/host-only"
python3 -B "$s/check-model.py" model.log model-kgsl.txt
python3 -B "$s/check-model.py" ring-host.log ring-kgsl.txt --guest-log ring.log --mesh
```

检查器要求同一请求号、正确像素、工作进程 PID、KGSL 上下文的创建与销毁、提交和完成序号匹配。真机另须核对同一客户端的映射、释放和关闭。两种通过结果都会标记 `CGL=untested`。

## 实验性系统 OpenGL

- [小米 Pad 6 Max](https://github.com/a414339491-source/xiaomi-pad6max-macos/blob/2da9d36b23f9dd214ef22a7a56d3513519f2cd3b/scripts/apply_yudi_metal_patches.py#L46-L71) 提供了系统 GL 渲染器选择设备的线索。原 B13 的 Apple1、Apple2 和 Mac2 为真，GLD 查询的 Apple7 和 Apple5 均为假。仅登记 `IOGLBundleName` 会触发 `Unknown GPU!!`。实验插件只对来自 `AppleMetalOpenGLRenderer` 的 Apple5 查询选择兼容配置，其他调用沿用原答案。这不保证完整的 Apple5 功能。`family-log.patch` 是独立的旧诊断补丁，不与新补丁叠加。
- 实验插件补齐离屏 drawable 和 GL 队列创建，`gld-reflection.inc` 传递由着色器生成的参数绑定描述，仍由 B13 的原队列提交。无默认帧缓冲，应用须自建 FBO，未接入窗口表面。插件在实际创建管线时处理系统 GL 函数。参考 [NativeMetal 的 GLCoreIR 接口](https://github.com/UniXNU/NativeMetal/blob/db624fa171b0a414a6fd400b20a479749941d123/objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm#L42450-L42488)，调用同版 GLD 和 LLVM。当前限定 GPUCompiler 32023。其他版本不加载。归档格式按 M2V 自带的 `metal2vulkan-devtools/src/metallib.rs` 对齐。
- `gld-render.inc` 处理 GLD 的编码器状态。当前范围限于能够由现有队列实现的默认状态、单视口和不依赖特定顶点的平滑插值或常量着色。`gld-function.inc` 对要求平面插值的 AIR 返回不支持。尚未实现首顶点与末顶点语义的完整映射，无法保证任意应用正确显示。
- 仅在可恢复的独立测试盘上使用。`build-gld-kc.py` 重链前会核对原 KC。系统路径仍经 Metal 和 Turnip。未开启实验选项时，正常 B13 和桌面包不变。

```bash
s="$PWD/tools/glmark-native/freedreno"
w="$PWD/out/fdgl"
bash "$s/prepare-gld.sh" "$w/b13"
# Linux 构建机。按顺序提供套件内核目录、原厂 KC、同版访客内核和当前 B13 的 KC
GLD_KC="$w/experimental-gld.kc"
python3 -B "$s/build-gld-kc.py" "$KIT_KERNEL" "$STOCK_KC" "$GUEST_KERNEL" "$CURRENT_KC" "$GLD_KC"
# 在配有 Xcode 的 macOS 构建机执行
bash "$w/b13/source/xnulinux/gpu/xnu-m2v-remote/build-metal-guest.sh" "$w/guest"
# 使用同一次开发构建的 release 和固件配套目录
python3 -B "$s/prepare-trial.py" "$STATE" "$w/kit" "$w/link" "$w/system-gl" \
    --guest-release "$GUEST_RELEASE" --guest-firmware "$GUEST_FIRMWARE" \
    --experimental-apple-gld-kc "$GLD_KC"
```

在普通登录用户下运行 `./cgl-probe --apple-metal` 和 `./cgl-legacy --apple-metal`。需要追踪时仅给测试进程设置 `XNU_CPU_METAL_TRACE=1 YUDI_CGL_CAP_LOG=1`。普通无参数探针要求系统 CGL 直接返回 Freedreno，当前没有注册这种系统驱动。

**进入跑分的条件**是对应配置退出码为 0，两次三角形内部为 `ef2b5bff` 和 `11ca47ff`，外部始终为 `0000ffff`，无软件回退，且关联到同一个客户端工作进程的 KGSL 提交和完成。单独的设备名、清屏、队列初始化和直连用例均不能替代这一步。

### 从一次采集判断结果

```bash
python3 -B "$s/check-model.py" cgl-host.log cgl-kgsl.txt --guest-log cgl.log --cgl legacy
```

Core 探针用 `--cgl core32`。检查器要求隔离单次进程生命周期并保留完整输出和退出码，混入其他新建客户端或截断日志会导致检查失败。B13 的 `take()` 对同进程每秒只保留一次低于 15 ms 的完成采样。校验要求至少一次同进程的完整 64 × 64 RGBA8 Render 采样，另行核对两次绘制的四个实际像素和该上下文全部 KGSL 提交与退休序号。采集只覆盖一个测试进程时，可设置 `YUDI_CGL_IR_TRACE=1` 和 `XNU_CPU_METAL_TRACE=1` 将两段测试着色器写入该进程的标准错误流。不要对普通应用或桌面全局启用。保留原始文件到本地私有证据目录。

可对上述完整标准错误流执行 `bash "$s/check-air.sh" "$M2V/crates/metal2vulkan-air" probe.err "$w/air-check"`。需要已固定的 M2V 源码、Rust 1.100.0、离线缓存的 sha2 0.11.3 及其依赖、LLVM 14 和 C++17。脚本用同一份元数据处理代码回放两个阶段，检查 M2V 的解码和函数特化。实际 GPU 提交和读回仍需要实机。归档中移除 GLD 生成器自用的 `gld.plugin_info` 根引用、非 MSL 的 GLSL 来源标记及无双精度操作时多余的 `native_double_disable` 选项。保留 AIR 输入输出、参数、资源布局和其他编译选项。

## 构建 glmark2

[上游 2023.01](https://github.com/glmark2/glmark2/blob/2023.01/meson_options.txt) 没有 CGL 平台。交叉构建脚本接入 CGL 并调整自带 PNG 和 JPEG 的编译配置。`cgl-depth.patch` 只在深度贴图的初始化中把桌面 GL 的读写颜色目标设为 `GL_NONE`，并在检查后恢复画布。仍使用上游着色器、绘制内容、帧循环、参数和计分代码。交叉构建还需 GNU patch。每次使用新输出目录。

```bash
curl -fL https://codeload.github.com/glmark2/glmark2/tar.gz/refs/tags/2023.01 -o "$w/glmark.tar.gz"
bash "$s/build-glmark2.sh" "$w/glmark.tar.gz" "$w/glmark-build"
bash "$s/build-window.sh" "$w/glmark-build"
bash "$s/package-glmark2.sh" "$w/glmark-build" --window
```

两个程序都用 glmark2 的 FBO。`glmark2-window` 在每一帧用 `glReadPixels` 读出 RGBA 并通过 AppKit 窗口显示。窗口可关闭，Esc 也可结束。右侧有监控浮窗时，设置 `GLMARK2_PREVIEW_LEFT=1` 可给它留出位置。窗口帧率包含读回和 AppKit 开销，不代表原生交换缓冲性能。桌面最后的共享单拷贝只描述合成后到平板的传输。

在兼容模式验收通过后，以图形会话用户在空目录解包。检查实际运行用户能读取全部 136 个素材，不能只验证归档。套件提供的运行脚本会在启动前校验文件内容。旧的受限权限包会导致着色器读取失败，甚至引起地形场景退出，不能用来计分。

```bash
tar xzf /path/to/glmark2-cgl.tar.gz
GLMARK2_PREVIEW_LEFT=1 ./run-glmark2.sh window -b build:use-vbo=true:duration=25
# 完整运行只在独立诊断会话中进行，确认前一项通过后再继续
./run-glmark2.sh offscreen
```

单独验证可见窗口时可在构建机执行 `bash "$s/build-visual.sh" "$w/glmark-build"`，将 `cgl-visual` 传至测试访客，按普通桌面用户运行 `./cgl-visual --apple-metal`。程序绘制 640 × 480 的彩色旋转图案，最长 50 秒，逐帧读回并主动间隔 16 毫秒。这项检查只验证窗口显示，不计入 glmark2 分数。

记录退出码时先单独换行打印标记，再输出日志末尾。不得仅靠有无总分判定成功，逐场检查素材错误、初始化失败、场景数、实际画面和 KGSL 完成情况。任何渲染进程异常退出都应锁存并停载。

### 只继续未跑完的项目

在构建机上使用 `python3 -B "$s/scene-list.py" "$w/glmark-build" 13 33 > remaining.txt` 按原版顺序导出第 13 至 33 项。范围从 1 开始，包含首尾。把文件放到访客命令行套件的目录，运行 `./run-glmark2.sh window -f remaining.txt`。保留每项结果，不把部分成绩相加或当作完整跑分。

## macOS 窗口应用

完成 `build-glmark2.sh` 后，在同一构建目录执行以下命令。输出为 `glmark2-app.tar.gz`，与命令行套件分开。程序直接在同一进程运行上游 glmark2，不需要浏览器。当前只适用于实验版访客，未做 macOS 公证。

```bash
bash "$s/build-app.sh" "$w/glmark-build"
```

将归档传到测试访客后，在普通桌面用户的终端进入文件所在目录。先确认没有同名应用。脚本不会替换已有安装。

```bash
(
  set -eu
  mkdir -p "$HOME/Applications"
  dest="$HOME/Applications/glmark2.app"
  test ! -e "$dest" && test ! -L "$dest" || exit 2
  tar -xzf glmark2-app.tar.gz -C "$HOME/Applications"
  "$dest/Contents/MacOS/glmark2" --check-kit
  open "$dest"
)
```

- **动画演示** 使用上游 `build:use-vbo=true`，运行 25 秒。**单项**从上游 `DefaultBenchmarks` 选择对应参数。**完整测试** 传入上游默认负载，共 33 项，约 6 分钟。右侧有安卓性能面板时保留默认的窗口位置即可。
- 每轮在 `~/Library/Logs/yudi-glmark2/` 下建立独立目录。`run.log` 和 `results.xml` 是原始输出。正常返回后生成 `scenes.tsv` 与 `summary.txt`。单项只显示帧率和帧时间。窗口读回会计入这些数字。
- 不用原始日志里的分数判断是否通过。提前退出、初始化失败、结果不全、日志明确报告软件回退或无可用硬件标识的运行不计总分。完整测试结束后还须观察者确认画面。看见黑屏、缺图或闪烁时按 Esc 结束，保留现场。这些检查无法替代 KGSL、实际像素与桌面稳定性验收。
- 12 月 20 日实机上，独立窗口版的马模型显示了 594 帧，耗时 25 秒，场景报告 24 FPS，平均 42.121 ms。该次 1,783 次 KGSL 提交均完成。这是一项单独的窗口结果。后续桌面应用演示在另一版插件上显示 761 帧，场景报告 31 FPS，平均 32.879 ms。两次的录屏和插件条件不同，不能用这组数字估算性能增益。

### 当前验收边界

- 测试应用已在访客安装，素材校验、菜单、单项结果、原始日志和 XML 输出可用。补齐高度贴图后，[同一次运行完成了全部 33 项](../../../docs/GLMARK2-20261220.md)，第 12 项返回 33 FPS。第 19 项降至 5 FPS。第 21 项触发软件回退，原始分数 29，未计入纯硬件成绩。
- 窗口纹理全黑时，反射中只有常量缓冲区。补齐纹理和采样器后，`nearest`、`linear`、`mipmap` 三个滤镜都通过了上游参考像素检查，窗口里能看到转动的木箱。
- `ideas` 触发 M2V 片元翻译失败，日志报告软件回退。`shadow` 在颜色读写目标修正后能显示地面和阴影，马身缺失。当前不能只凭场景报告的帧率判断画面正确。
- 回退检测可独立验证。执行 `c++ -std=c++17 "$s/check-window-result.cpp" -o "$w/check-window-result"`，然后运行 `"$w/check-window-result"`。另可依次传入一份含软件回退的日志和一份正常硬件绘制日志。
- [Freedreno 可见输出原型](direct/README.md) 在离线模型中复用现有共享映射和双缓冲，四帧逐像素检查通过。每帧的标识与代次占 16 字节请求和 16 字节完成通知。这个数字不含初始化与绘制命令。尚未在平板验证 DMA-BUF 纹理导入和 AppKit 读写同步。

## 同芯片项目中可以复用的部分

小米 Pad 6 Max 的 [A730 勘误](https://github.com/a414339491-source/xiaomi-pad6max-macos/blob/2da9d36b23f9dd214ef22a7a56d3513519f2cd3b/patches/yudi-a730-errata.patch) 有参考价值。该项目使用原生 Adreno 驱动。它的内存映射、屏幕时序和离屏基准不能直接用于 yudi 的 Android 宿主。

- 当前 [Mesa 设备表](https://github.com/lfdevs/mesa-for-android-container/blob/c49a0725df902d3da44a3e31a6fdc9cfba74a66b/src/freedreno/common/freedreno_devices.py#L1140-L1159) 将芯片 0x07030002 归到 FD725，A730v3 与 A725v1 共用标识。A7xx Gen1 预取限制、S2EN 采样辅助线程和 Turnip 输出对齐已有对应处理。本实验只构建 Gallium，不会编进 Turnip 的着色器代码。
- 余下两个具体差异为 IR3 的半精度与全精度寄存器别名是否共用分配位图、TP UBWC 提示是否启用。若后续着色器或压缩纹理样例出现像素错误，可针对这两处对照。尚未移植，不能用它们解释 CGL 识别设备阶段的失败。
