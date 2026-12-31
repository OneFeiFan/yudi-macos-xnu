# 在 macOS 里直接运行显卡驱动

**Adreno 730 原生桌面已完成[组合验收](../../docs/REC-TRACKPAD.md#组合验收)。** 目标是让 [TurnipMetal](https://github.com/yzddmr6/TurnipMetal) 在 macOS 进程内直接生成显卡命令，Linux 的 KGSL 只负责映射内存、提交任务、供电和故障恢复。

| | 历史 B13 | 这条路线 |
| --- | --- | --- |
| 画图命令 | 逐条经共享环传给 Linux | 在 macOS 进程内生成 |
| 等待完成 | 两侧睡眠轮询，每次最长 1.28 ms | 读显卡写回的编号，由门铃和中断唤醒 |
| 显存 | 大多由 Linux 分配 | macOS 的内存，借给 KGSL 映射 |

## 已完成

| 部分 | 内容 |
| --- | --- |
| [wire.h](wire.h) | 两侧共用的请求流：映射、填充、解除、提交、重置 |
| [guest/](guest) | 替换 TurnipMetal 的 `GpuSpace`，实现它要求的 `GpuRings`。其余内核核心不改 |
| [host/serve.c](host/serve.c)、[main.c](host/main.c) | 服务进程 `yudi-gpu`。把 macOS 的内存页放到自己的指定地址，按地址导入 KGSL，提交任务，并核对 KGSL 是否杀掉了上下文 |
| [host/yudi_gpu.c](host/yudi_gpu.c) | 模块 `yudi_gpu.ko`。把 macOS 的内存页映射给服务进程，传递门铃，任务完成时在中断里通知 macOS |
| [host/xnu-ko.patch](host/xnu-ko.patch) | `xnu.ko` 的接入，只通过 [gpu-link.h](host/gpu-link.h) 的四个函数使用上面的模块 |
| [guest/YudiGpu.cpp](guest/YudiGpu.cpp) | macOS 内核扩展的外壳，代替 KC 中的 `XnuCpuMetal` 和 `XnuDrm`。已用真实的 XNU 头文件编成 arm64e 目标文件，已链接为原生 KC。[stage.py](guest/stage.py) 把它和 TurnipMetal 的内核核心放到一个目录 |
| [host/probe.c](host/probe.c) | 探针 `yudi-gpu-probe`。不需要 macOS 和任何模块，在平板上直接检查上述 KGSL 行为 |
| [build/](build) | `service.sh` 编译服务和探针，`metal-local.sh` 编译 macOS 驱动（[固定输入和增量构建](launch/README.md)），`kit.py` 核对并收集离线组件，`gpu.sh` 随包启动服务，`collection.py` 供 KC 打包使用 |
| [turnipmetal/a730.patch](turnipmetal/a730.patch) | TurnipMetal 用户态改为 Adreno 730。在 `9800a18` 上依次应用芯片、[进程内编译](turnipmetal/local-compiler.patch)、[计时指令](turnipmetal/a730-packets.patch)和[桌面布局](turnipmetal/linear-scanout.patch)补丁 |
| [host-events.patch](../../source/xnulinux/xnu-patches/options/host-events.patch) | macOS 内核收到来自 Linux 的设备中断。重建时加 `XNU_HOST_EVENTS=1` |

`xnu.ko` 是专有模块，不能使用只对 GPL 模块开放的内核函数，所以分成两个模块，`yudi_gpu.ko` 先加载。

## 平板的 KGSL 怎样处理内存

以下来自对 OS3.0.6.0 中 `msm_kgsl.ko` 的反汇编，并与 [mesa-for-android-container](https://github.com/lfdevs/mesa-for-android-container) 的实机做法对照。

- `gen7_x` 都支持缓存一致，即显卡可以探测 CPU 缓存。但内存必须是写回模式，否则这个标志会被清除。
- 按 dma-buf 导入时，缓存模式标志被静默丢弃，显卡因此读不到只在 CPU 缓存里的数据。按用户地址导入则保留。
- 按用户地址导入并要求共用地址时，显卡地址等于进程地址，范围是 `0x1000000000` 到 `0x4000000000`，共 192 GiB。
- 虚拟对象（VBO）会给整段地址逐页建立映射，这个版本忽略 `KGSL_MEMFLAGS_VBO_NO_MAP_ZERO`。不能用它预留大段地址，所以不支持稀疏资源。

服务在第一次导入后核对地址和标志。扩展启动时再让显卡实际读写一次缓存中的数据，不符合就不发布显卡，并在日志中说明。有的内核声称一致但实际不一致。

macOS 运行期间一直处在 `xnu.ko` 的初始化函数中，这时失败退出不受模块引用计数保护。释放访客内存前先通知服务退出，最多等十秒。仍有人持有内存页时，模块保持加载，内存留到重启。

**任务是否完成以显卡写回的编号为准。** KGSL 杀掉卡死的上下文时，会把自己的编号直接跳到最新，只看它会把没画完的任务当成已完成。这里每次提交都附带一小段命令，把编号写进 macOS 的内存。两个编号对不上，就说明这个环被杀了。KGSL 随后会去做别人的任务，所以恢复时按坏掉的环追究，不按当前的环。

## 与原项目的差别

- 桌面可以随时插队。其他程序之间只在任务之间轮换，不在任务中途切换，与安卓相同。
- 不支持稀疏资源、光线追踪和 64 位原子操作，驱动如实报告。
- 恢复时四个上下文一起重建，其他程序未完成的任务会重做。

## 测试

需要 GCC 13、Python 3 和 TurnipMetal `9800a18` 的检出目录。

```sh
bash tools/gpu-native/tests/run.sh /path/to/TurnipMetal                       # 内核核心，KGSL 为模型
sudo TURNIPMETAL=/path/to/TurnipMetal python3 -IB tests/test_gpu_native.py    # 虚拟机端到端
python3 -IB tests/test_gpu_native_kit.py                                      # 运行包
K27_SOURCE=/path/to/k27/xnu python3 -IB tests/test_rec_assertions.py          # macOS 内核补丁
```

[upstream.py](tests/upstream.py) 列出了对原测试的每一处改动和原因，上游变化时会停止。模型测试开启 ASan 和 UBSan。

虚拟机中运行真实的内核扩展类、`yudi-gpu` 和 `yudi_gpu.ko`。覆盖零散内存页的读写、四个环并发、任务卡死被杀、服务被强制结束、macOS 先停机、显卡不能探测缓存，以及结束后每个内存页都没有遗留引用。

`yudi_gpu.ko` 和打上补丁的完整 `xnu.ko` 已用 FKI 源码 `fc0dfd5`（5.10.272）以 GCC 编译为 ARM64，新增的外部符号只有上述四个函数。**这两份产物不能上机：** 平板内核要求用 Clang 和 CFI 构建。

**虚拟机里的 KGSL 是[替身](../../tests/gpu_native_vm/kgsl.c)**，导入规则按上面的反汇编编写。优先级抢占和故障后的编号跳变仍要在平板上核实。

730 的用户态在 Linux x86_64 上用上游自带的后端测试验证：打上补丁后，把 Mesa `4104022` 的检出目录设为 `METAL_MESA_SOURCE`，运行 `tests/backend/run.py`，全部通过。测试比较的是生成的命令和着色器，没有在显卡上执行。

## 构建与交接

按照[构建与验收](../../docs/REC-AI-GUIDE.md)准备输入。按[离线复现](launch/README.md#离线复现)分别装配组件和启动包。最终 KC 只接受 YudiGpu，配套模块为 yudi_gpu.ko 与 xnu.ko。离线目录不带启动器。另见[实际启动链与故障边界](launch/README.md)。
