# 原生桌面试验入口

## 橙狐和运行包的分工

[橙狐镜像](../../reproduce/fox/README.md)提供原菜单、选包和存储检查。启用原生入口时，[activate.sh](activate.sh) 先确认原菜单及 `rec/stock.sha256` 中的文件与镜像相符，再将运行包的 [menu.sh](menu.sh) 临时绑定到 `/system/bin/yudi-recovery.sh`。解除绑定后，原菜单重新可见。这个操作不改写恢复分区。

菜单检查当前选择后转交同一运行包的 [yudi-recovery.sh](yudi-recovery.sh)。该脚本读取同目录的 [yudi-frames.sh](yudi-frames.sh) 核对出帧，收到停机请求后才调用 [yudi-stop.sh](yudi-stop.sh)。橙狐镜像中同名文件属于原始镜像清单，缺失时入口校验会失败。

## 实机边界

在 26B123 的工作盘上，宿主能等到 XNU 注册 GPU，访客报告 Adreno 730，共享显示池已建立。首次运行没有产生有效的桌面帧。系统拒绝 `MTLCompilerService` 读取 `/Library/GPUBundles/TurnipMetal.bundle/Contents/Resources/libAdrenoCompiler.dylib`，随后 WindowServer 退出。主驱动和编译插件均通过签名检查，两个 CDHash 也已存在于实机加载的信任缓存中。

**首版插件加载方式未通过实机验收。** 保留隔离和签名检查。不要在其他工作盘重复安装这个故障组合。上游[打包脚本](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/7e6ee045c7da64aacc8f24fb7ec8e6a7ea2e34e0/tools/build-support/desktop.py#L161-L198)把驱动放入独立的项目镜像，使用系统扩展目录。那块板的镜像和引导程序不能直接套用到 yudi。

[新版补丁](../turnipmetal/local-compiler.patch)由系统编译服务负责 AIR 特化，在自有驱动进程中调用同包的 Adreno 编译器。编译键和缓存与原版分开。接口参考 SnapMetal 的 8fe64cb8599dcb37e6d922eb9204477d60a7c719，具体文件及来源见补丁头。编译成功不能代替实机验收。

在 26B123 的实机上，调整插件后进入绘图提交，随后 A730 指令处理器拒绝 0x70d90001。[计时补丁](../turnipmetal/a730-packets.patch)与锁定版 Mesa 的 A7XX 序列一致。结束采样先等待空闲，再读取 A7XX 计数器。不能发出 A8XX 专用的 CP_BARRIER。保留公共 Mesa 的其他芯片分支。整包搜索字节序列不能验证实际发出的指令。

即使首帧回执显示通过，也要读屏核对。曾有一次接收了同步帧，屏幕与三份共享源都出现竖纹。1280×800 的单平面 `&BGA` 以 5120 字节为一行，XnuDisplay 会按原始平面偏移和行距读取 BGRA。驱动却曾在前 28672 字节写入分块压缩标志，三份样本都含 16000 个非零标志，与每块 16×4 像素的数量一致。[布局补丁](../turnipmetal/linear-scanout.patch)让使用该格式的单平面四字节像素走线性布局。其他格式和私有图像保留各自布局。

### 已呈现桌面后的控制台故障

线性布局版 `kit-f7325181c9f4085c` 已从工作盘进入 1280×800 桌面，面板和共享源画面正常，计算器能交互。Safari 负载 150 运行到 114.53 秒时记录 1920 帧，其中 WebGL 618 帧，错误数为 0。首次播放启动后监测到 scanout_incomplete，随后宿主内核异常重启。没有取得 x420 帧回执，未确定这两个现象存在因果关系。该包已停用作测试候选。

旧宿主模块 f08361cf 的 `xnu_hook+0x12e0` 命中数组越界检查，控制台写入共享日志行时索引已达 1000。原生[宿主补丁](../host/xnu-ko.patch)仅为收集和快照加锁，保留每行 999 字节分段。过滤和输出在释放锁后执行。不同 CPU 完成的独立行可能先后到达，关联回执时核对启动、会话和标记。用[定点测试](../../../tests/test_gpu_console.py)验证实际合并的代码。`kit-f21447e39a30bda6` 替换宿主模块为 7652618e，保留原有驱动、KC、缓存和显卡模块。判断恢复需单独核对实机和正常卸载结果。

### 原生桌面与画面比对

`kit-27517be01ebde929` 在复制共享画面前后核对 GPU 写入状态。写入尚未完成或复制期间发生变化时，显示驱动推迟发布并重试。启动时，GPU 预热等待会让出 CPU，宿主在收到真实请求后才发送应答通知。

本次 Safari 负载 150 持续 240.06 秒，含双窗口缩放、最小化和恢复。页面记录 3,083 帧，其中 WebGL 1,965 帧，页面错误为零，最长间隔 1,901 毫秒。从打开页面到收到完成回执，显示桥记录 4,300 个共享单拷贝新帧，未再触发画面比对拒绝。

首次播放时 Safari 遮挡了播放器。用系统 `open -n` 把播放器带到前台后，22 秒的 3840×2160 Main10 片段输出 528 帧 x420 IOSurface，两次面板采样均显示视频且画面有变化。片尾回到静止桌面时，采集器仍处于 active，触发一次 `presentation_stalled`。重新采集时，窗口能放大和恢复，WindowServer 进程未变。后续测试应核对前台窗口与屏幕画面，确认所有动态负载结束后及时切到 idle。锁屏和解锁后的组合负载仍待验证。

## 独立核对运行文件

[共享文件构建和装配](../../reproduce/host/README.md#独立装配-rec-数据)只使用本轮输出、源码和固定上游输入。[数据装配器](shared.py)分开核对 55 项共享文件和 [17 项原生组件](../../../manifests/native-components.json)。[共享清单](shared-lock.json)中 53 项固定，另两项为恢复镜像输入清单和显式指定的工作盘路径。该入口不打开旧 REC 归档或目标磁盘，也不生成启动器。回执始终标明 `bootable=false`。

## 离线复现

下列步骤描述有完整配套材料时的原启动包流程。独立重建时不从旧归档或设备补件。

先按[组件说明](../../../docs/REC-AI-GUIDE.md)生成 `WORK/native` 及其输入。此处所有命令都从源码根目录执行，输出留在私有目录。

- 使用 Python 3.11、bubblewrap、LLVM 21.1.8、ld64 956.6、glslang 16.7.0、rcodesign 0.29.0 和 MacOSX26.1.sdk。把 SDK、交叉链接器前缀、签名工具文件及 glslang 可执行目录分别设为 `SDK`、`PREFIX`、`SIGN` 和 `GLSLANG`。工具链路径和 SDK 摘要检查见 [metal-local.sh](../build/metal-local.sh)。
- `TURNIPMETAL` 指向固定的干净检出。输入目录 `INPUTS` 需提供 `git/verified` 下的 Mesa Git 仓库，以及 LLVM 21.1.8 的 `llvm`、`cmake`、`third-party` 三份源码压缩包。提交和输入摘要取自 TurnipMetal 固定版本的 pins 及本项目 [驱动回执](metal-lock.json)。构建在不联网的编译环境中进行。
- `REC_ARCHIVE` 是与本机工作盘及恢复环境配套的私有原始材料。只导入 [package.py](package.py) 选定的共享模块、库、固件清单、内存工具、启动探针、基础信任缓存和 Wi-Fi 依赖。探针中的工作盘身份和启动分区摘要不能跨设备使用。程序会重新绑定 KC、模块与缓存，不复制旧图形服务或旧启动器。此输入、Apple 文件、用户数据和编译产物不在源码包内。
- 在 Linux 上以 `tar --owner=0 --group=0` 打包，平板在新建的 root 私有目录内使用 `tar -xzof` 解包。先核对整包摘要，再核对设备属主、文件清单、配套固件和实际工作盘。未验证前不得覆盖当前入口。

```bash
G=tools/gpu-native
bash "$G/build/metal-local.sh" "$BUILD" "$TURNIPMETAL" "$INPUTS"
python3.11 -IB "$G/tests/linear-scanout.py" "$BUILD/metal/TurnipMetal"
python3.11 -IB "$G/launch/package.py" "$REC_ARCHIVE" "$WORK" "$BUILD/metal/out" "$BUILD/metal.tgz" "$SLOT"
python3.11 -IB "$G/launch/migration.py" "$BUILD/metal.tgz" "$PREVIOUS_METAL_SHA256" "$BUILD/migration.tar"
bash "$G/build/diagnostics.sh" "$DIAG"
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags='-s -w' -o "$BUILD/deliver" "$G/launch/deliver.go"
```

传送工具也已使用 OrangeFox 16 源码所带的 Linux Go 1.23.4 从空缓存构建。系统 PATH 没有 Go 时，将上面传送工具行中的 `go` 改为 `"$FOX16/prebuilts/go/linux-x86/bin/go"` 即可。宿主蓝牙仍使用其锁定工具链。

用短命令 `bash tools/gpu-native/build/metal.sh "$SDK" "$WORK"` 时使用同一套工具和补丁。预先将源码和已校验的依赖放在 `$WORK/TurnipMetal` 与 `$WORK/inputs`。输出目录 `$WORK/release` 必须尚不存在。

脚本按顺序应用 a730.patch、local-compiler.patch、a730-packets.patch 和 linear-scanout.patch。常规复现用上面的全量命令。已有早期基础构建（原 libadreno.a 的 SHA-256 前缀 8f1ee927）时，第四个参数可指定该构建根目录。此时脚本核对归档、编译器、头文件与编译命令，按新补丁重编 record.cc 并重新链接前端。原目录保持不变。当基础库已包含 7e40c08b 的 A730 修正时，直接复用该库，仍检查对应补丁。增量方式不生成上游测试程序。修改源码产生不同摘要时，默认不予打包。用 YUDI_METAL_CANDIDATE=1 可以单独产出供审核的候选文件，package.py 仍核对整个锁文件。

[迁移器](migration.py) 使用当前运行包配套的主驱动摘要和归档。PREVIOUS_METAL_SHA256 是原有 TurnipMetal 可执行文件的摘要，首次安装用 absent。先核实当前进程未加载要更新的插件。在访客中将迁移包传到 root 私有的 `/private/var/tmp/yudi-metal.XXXXXXXX` 临时目录，独立核对外层摘要后再解包并在该目录运行 `/bin/sh ./apply.sh`。脚本仅支持同一编译器库的升级，会保留原插件，并在安装后校验失败时尝试恢复。记录输出的 METAL_INSTALLED 和 METAL_SAVED 并复核实际加载。

[deliver.go](deliver.go) 只在本机共享套接字空闲时传输一份与摘要相符的归档。中途失败时不要覆盖已有服务。接收端需独立校验归档和安装后的签名。安装文件的签名检查无法证明编译进程能使用插件。

## 启动和收尾

原生候选目录为 `/data/adb/yudi-native`。只有在原会话已正常停止、模块均已释放且 stock.sha256 全部匹配时，才可切换本次启动的临时菜单。[activate.sh](activate.sh) 的 enable 和 disable 使用临时挂载，切换后仍需通过橙狐的独立启动页面交接显示和输入。不会写入恢复镜像。回到旧菜单前先核对工作盘已卸载并保留失败回执。

1. 先核对当前回执、设备启动编号、模块、服务进程和运行路径。本次启动专属的日志以工作盘状态目录的 `visible-ab/zero-diag-recovery-<session>` 为前缀。捕获程序在插入 XNU 前必须收到内核标记。
2. 显卡模块装入后，服务打开 KGSL 并等待 XNU 注册。在 `yudi_gpu_start` 之前打开通道会返回 ENODEV。服务限时等待，遇到 EBUSY、EPERM 或错误路径立即失败。注册成功才检查两个设备描述符、桥接与硬件型号。
   进程打开两个文件描述符只能证明通道存在。显示桥再次打开 KGSL 时，可能阻塞访客的第一笔计时任务。启动器从本轮内核采集标记之后检查准确的芯片编号和非零可用容量。只有访客已通过计时与缓存一致性自检，才记录 `guest_gpu_ready` 并启动显示桥。两个时刻都应早于第一帧。

3. 还需确认访客识别显卡、桌面进程实际加载对应 bundle、共享新帧单次拷贝、同步信号和显示翻转。黑屏、进程退出或挂起时先停载和保全，不能把持续重复的面板翻转当作桌面首帧。
4. REC 中使用随包构建的诊断脚本。将 `YUDI_GPU_DIAG_CONSOLE` 指向当前 XNU 的 console_in，`YUDI_GPU_DIAG_SESSION_DIR` 指向配套 visible-ab，`YUDI_GPU_DIAG_READER` 指向该诊断目录的 source-reader，并导出 `YUDI_GPU_DIAG_REC=1`。采集结果仍保存在原 first-fault 目录。小段传输每行等待访客确认，完整校验后才执行。两个 2880×1800 RGBX 缓冲均保留填充及前后翻转日志。没有可关联的共享 serial 时不能判定哪一帧真正上屏。
5. 通过桌面核验后按[设备验收](../../../docs/DEVICE-20261212.md)完成组合负载。正常退出需有同轮 APFS 卸载、访客停止、加载器退出和模块释放证据。没有成功呈现时即使停机正常也应保留失败状态。重新启动同一版本验证后，才可退役旧运行包。
