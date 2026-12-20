# 在 yudi 上对照原生 GLES 和 Metal

[原生 CGL 与 Freedreno 的接入实验](freedreno/README.md)单独记录了宿主、共享环与 macOS 的验证结果。

这个离屏测试用于定位提交与等待的开销。无需浏览器、WebGL、窗口合成或垂直同步。安卓运行 [glmark2 2023.01](https://github.com/glmark2/glmark2/tree/2023.01) 的 C++ 网格场景。macOS 用系统 Ruby 的 Fiddle 调用原生 Metal，重建同样的网格、投影和着色负载。这组对照测试使用的默认访客只有 Apple Software Renderer。另一个实验版本已验证系统 CGL 兼容模式硬件绘制，见上面的接入实验。

**读数是每秒完成的离屏画面数。** 两端的 API、驱动、编译器和应用端调用开销不同。这里不计算官方 glmark2 总分，也不推算桌面帧率。判断合批能省多少时间，先在同一端比较。

## 2026-12-20 实机结果

| 场景 | 安卓 GLES 单张 | Metal 单张 | 安卓 GLES 四张一批 | Metal 四张一批 | Metal 吞吐变化 |
|---|---:|---:|---:|---:|---:|
| 循环 1 次 | 1702.58 | 107.36 | 3612.70 | 292.29 | 2.72 倍 |
| 循环 64 次 | 979.38 | 101.72 | 1838.00 | 235.61 | 2.32 倍 |
| 条件分支 32 步 | 919.77 | 106.21 | 1635.01 | 297.85 | 2.80 倍 |

每档预热 1 秒、计时至少 5 秒。先跑安卓再跑 Metal。1280 × 800，RGBA8，32 × 32 网格，单次绘制 6,144 个顶点。每个绘制目标独立清屏并保存，按帧号每张转 0.6°。单张模式每画一张就等完成。四张模式在四个不同目标上绘制后只等一次，Metal 用一个命令缓冲和四个渲染编码器。**四张模式只能说明独立工作的合批潜力。** 不能要求桌面积压四个连续帧再显示。

| Metal 单张 | 平均提交前调用及提交耗时 | 平均完成等待 | 批次间隔 p95 | GPU 执行中位数（采样） |
|---|---:|---:|---:|---:|
| 循环 1 次 | 0.302 ms | 8.881 ms | 16.198 ms | 0.352 ms |
| 循环 64 次 | 0.342 ms | 9.342 ms | 16.414 ms | 0.957 ms |
| 条件分支 32 步 | 0.311 ms | 8.968 ms | 16.187 ms | 0.504 ms |

前三列来自所有计时批次，最后一列来自宿主 GPU 时间戳。每档匹配 5 条样本，共 30 条。以循环 1 次单张档为例，样本中从访客开始等待到 Vulkan 提交的中位数为 3.724 ms，提交到宿主记录完成为 1.649 ms，之后到访客返回为 4.250 ms。GPU 时间包含在提交到完成这一段内。各列中位数独立计算。当前结果支持优先检查提交前后等待，无法单独区分线程调度、队列和唤醒开销。

每个场景计时前读取四个目标，检查着色和覆盖范围。两端共 12 对，覆盖像素数最大差 5，红通道大于 12 的像素数最大差 426。该检查可以发现空画面或明显的工作量错配，无法证明逐像素一致。首故障记录未见新事件。离屏结果不代替桌面、共享单拷贝、锁屏或组合验收。

## 构建

使用 Bash、curl、Python 3、GNU tar、sha256sum 和 Android NDK r27。以下命令在仓库根目录执行。构建脚本固定上游压缩包摘要，仅在临时构建目录把 GLAD 头替换成系统 GLES2 头。编译产物与 shader 一起使用。

~~~bash
export ANDROID_NDK_HOME=/path/to/android-ndk-r27
dir="$PWD/out/glmark-native"
bash tools/glmark-native/build.sh "$dir"
~~~

实测环境为 WSL、Clang/LLD 21、NDK 27.0.12077973 的 Windows sysroot。使用这个组合时，另设 `CXX_ANDROID=/usr/lib/llvm-21/bin/clang++`，并将同目录的 `ld.lld` 加入 PATH。默认的 NDK 原生编译器入口未在本次实测。

## 运行

先按 [B13 采集流程](../../docs/B13-DELIVERY.md) 启动采集，确认当前宿主、GPU 提交和完成、首故障及像素探针就绪。离屏阶段将画面预期设为 `idle`，持续监视严重故障。两个负载分时运行，遇到首故障立即停载。不要运行组合脚本的 `setup` 和 `load` 来启动这个测试。

**安卓**将整个 `android/` 目录复制到设备专用空目录。在目录内执行下面两条命令。记录 stdout 到 `egl.log`。测试需要可使用 EGL 的 Android shell。预检成功后才计时。

~~~sh
GLMARK_CHECK=1 ./glmark-grid
./glmark-grid
~~~

**macOS** 将 `metal.rb`、`probe.rb` 和构建输出中的 `shaders/{conditionals-step-conditional,loop-step-loop}.all` 放入同一空目录。在已登录的 arm64 图形用户会话内执行，完整保留计时那次的输出。检查设备名和三组像素校验。

~~~sh
/usr/bin/ruby probe.rb
/usr/bin/ruby metal.rb --check
/usr/bin/ruby metal.rb
~~~

使用项目已有的访客传输通道时，可先在主机生成校验过的输入。将 `fixture.txt` 交给同轮 `collect-gpu-guest-incident.sh console-send`，设置 `YUDI_GPU_DIAG_CONSOLE` 指向当前工作盘的控制台，核对 `YD_GLM_READY` 后运行。不要使用默认旧盘的控制台。

~~~bash
python3 -B tools/glmark-native/guest-payload.py "grid-$(date +%s)" \
  tools/glmark-native/{metal,probe}.rb \
  "$dir"/android/shaders/{conditionals-step-conditional,loop-step-loop}.all > "$dir/fixture.txt"
~~~

**分析**普通报告读取两份计时输出。需要分段时，将带有设备单调时间戳的访客控制台记录保存到 `metal.log`，附一行 `gpu_pid=数字` 指向本轮绘制进程对应的宿主 M2V worker，并加 `--host 本轮的host.log`。采集需要 B13 的 `m2v_xt10base`、`m2v_xt10host`、`m2v_xt10` 和 `m2v_gpu`。使用进程、命令缓冲 UID、句柄和时间区间关联，只统计能唯一匹配且处于计时段内部的样本。时钟锚点偏移超过 200 微秒时停止分析。

~~~bash
python3 -B tools/glmark-native/report.py egl.log metal.log
~~~

安卓使用系统 GLES 驱动，设备报告 Adreno 730。Metal 使用 XnuCpuMetal、M2V 和 Turnip，报告 Adreno 725。实机设备树芯片 ID 为 `0x07030002`。本轮核对了 Metal 工作进程映射的 `libxnu_m2v.so`、`libvulkan_freedreno.so` 和 `/dev/kgsl-3d0` 描述符。两端名称不同，仍在同一台平板上运行。宿主库 SHA-256 为 `6a69e838096f165a161458dae27d574f8d051dc134f07dabd79de8cf1b6d2a43`。

原版场景和着色代码遵循 GPL-3.0-or-later。构建目录保留上游 COPYING 与 COPYING.SGI。分发构建产物时请同时提供对应版本的完整源代码、修改和构建方法。
