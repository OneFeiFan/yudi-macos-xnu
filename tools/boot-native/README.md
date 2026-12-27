# yudi Recovery 原生显示消费者

这是独立启动实验的屏幕端。它直接回应现有 B13 `display-bridge` 使用的 Anland 协议，无需 Android Activity、SurfaceFlinger 或另一个显示守护进程。仍需要 Linux、KGSL、显示和输入驱动、配套的访客与宿主程序。独立启动时已经在实机读到完整桌面。早期单平面版本在实体屏上花屏，改为复用橙狐的双路布局和面板时序后，实机已确认画面完整。

## 构建与离线检查

环境为 Linux，安装 `gcc-aarch64-linux-gnu`、`libc6-dev-arm64-cross`、`libdrm-dev`、GCC 和 ASan、UBSan。使用主仓内 GPLv3 的 [Anland 协议与套接字工具](../../vendor/anland/SOURCE.md)。从主仓根目录执行，输出目录必须是新目录。

```sh
mkdir -p out
bash tools/boot-native/build.sh out/yudi-panel
bash tests/test_boot_native.sh "$ANLAND_REPO"
```

`ANLAND_REPO` 为含 [c1f3916f](https://github.com/SuperTurtleDev/anland/tree/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d) 的 Git 工作区，或该提交的 [codeload tar.gz](https://codeload.github.com/SuperTurtleDev/anland/tar.gz/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d)。后者校验固定 SHA-256。测试从临时提取的源码编译真实生产端，经 Unix 套接字传递五个通道、两个缓冲、围栏及触摸消息。用 memfd、eventfd、模拟 ioctl 和合成输入替代 DMA 堆、GPU、KMS 与 evdev。验证两个缓冲的文件身份、0/1/0/1 轮转、空闲复用、双平面裁剪、停显及音量组合键。模拟两次清屏、共享绘制和空闲心跳的完成顺序，并检查围栏错误、原子提交失败和停机后不再派发缓冲或发布完成记录。该测试不生成实际屏幕像素。

## 与启动器配合

将静态 ARM64 `out/yudi-panel/yudi-native-display` 放在 Recovery 环境。只在橙狐解绑图层、释放 DRM master 和暂停输入后启动。第一个参数为 `/tmp/` 下私有 0700 目录中的新 socket 路径。之后可依次指定 DRM 卡和触摸设备路径。要求 root、可访问 `/dev/dri/card*`、`/dev/dma_heap/system`、`/dev/input/event*`，以及可用的触摸屏和两枚音量键。

* `YUDI_NATIVE_MODE` 记录首选物理模式的名称、像素时钟和行帧总长。`YUDI_NATIVE_READY` 表示通过 KMS TEST_ONLY 并开始监听，`left`、`right` 为左右平面 ID。让已有显示桥以相同路径连接。握手限制同 UID，且本次仅接受一个生产端。
* 两个线性 XBGR8888 目标轮换使用。每一帧都用同一个 framebuffer，左右平面各取 1440×1800，合为 2880×1800。面板按 DSI 首选时序工作，生产端仍使用 60 Hz 的协议配置。显示桥通过一次 GPU blit 写入其中一个目标。消费者只映射 4 字节索引，不映射像素。等待同步文件成功后调用阻塞式原子提交，旧目标退出扫描后才重新派发。无围栏的心跳只允许复用已经初始化的目标。
* `YUDI_NATIVE_FLIP serial=N slot=S done_ns=T fenced=F` 在首个成功翻转以及距上次记录满 5 秒后的下一次翻转输出。`serial` 是本进程的 KMS 计数，与访客帧号无关。`fenced=1` 包括初始化清屏和绘制，`fenced=0` 表示已初始化缓冲的空闲复用。
* 确认显示控制器接收首张共享帧时，先核对本次显示桥状态与 `.frames.csv` 中对应 `shared,1,0` 行，再要求本次仍存活的消费者有 `done_ns` 严格大于该行 `boottime_ns` 的记录。两端使用 `CLOCK_BOOTTIME` 纳秒。桥在发送后记时，消费者在阻塞式 KMS 成功后、发放下一个 eventfd 令牌前记时。每次只派发一个令牌，因此先前的清屏时间必然早于后续共享帧的发送。如果消费者先于桥取到时间，等下一次心跳或翻转记录。这个顺序验证了提交完成，仍需实机检查画面内容及交互。
* yudi 原生 DSI 面板为 2880×1800。实机 NVT 触屏的 X 范围为 0–28799，Y 范围为 0–17999。范围不能说明物理方向。单指向右时原始 Y 增大，向下时原始 X 减小。按各轴范围归一化后，面板 `x = 2879 × y_norm`，`y = 1799 × (1 − x_norm)`，跨过中线也使用同一公式。暂不处理多指手势、音频及设备热插拔。
* 双音量键同时按下时打印一次 `YUDI_NATIVE_STOP_REQUEST`，保持原进程直到宿主安排退出。正常停机后先停止桥，再终止消费者，等待进程退出并由橙狐接回 DRM 和输入。连接断开、围栏错误或提交失败时消费者解除图层并退出，启动器需另外确认 XNU 和生产端已经停妥。
* 检查 DRM master 交接、两路平面、同步文件、触控、背光和退出后恢复。用实机屏幕和 DSI 欠载计数核验显示结果。即使 KMS 翻转成功、缓冲区有完整像素，面板依然可能花屏。

## 分辨缓冲区内容与面板输出

在启动前保存正常橙狐的模式、平面和显示欠载计数。切换后比对同一启动中的增量，记录 `YUDI_NATIVE_MODE`、`YUDI_NATIVE_READY`、`YUDI_NATIVE_FLIP` 和实际屏幕。恢复时检查 `YUDI_GUEST_HALTED`、`YUDI_RECOVERY_RETURN status=0` 和橙狐画面。

只读诊断工具另行构建。标准 Android 读帧工具仍只接受指定显示桥和 `yudi-dma16`。恢复环境构建只接受默认独立显示命令、指定 socket、`system` 导出器与本机分配大小。

```sh
mkdir -p out
aarch64-linux-gnu-gcc -O2 -static -DYUDI_RECOVERY_SCANOUT \
    tools/gpu-b13/helpers/read-display-dmabuf.c -o out/read-native-frame
```

使用已连接的测试设备，按实际情况设置 `SERIAL` 和 `FD`。从 `/tmp/yudi-recovery-live/native.pid` 确认活动进程，用 `/proc/<PID>/fdinfo` 识别两个面板目标，并对照扫描槽位。不要假设文件描述符固定。静止时保存读取前后的翻转编号。若期间发生切换，记录为缓冲样本，不能对应某一次翻转。

```sh
adb -s "$SERIAL" push out/read-native-frame /tmp/read-native-frame
adb -s "$SERIAL" shell chmod 700 /tmp/read-native-frame
PID=$(adb -s "$SERIAL" shell cat /tmp/yudi-recovery-live/native.pid | tr -d '\r')
adb -s "$SERIAL" exec-out /tmp/read-native-frame "$PID" "$FD" > frame.raw
test "$(wc -c < frame.raw)" -eq 21430272 &&
    ffmpeg -f rawvideo -pixel_format rgb0 -video_size 2880x1800 -i frame.raw -frames:v 1 frame.png
```

读帧含分配对齐的尾部空间，只有前 20,736,000 字节属于可见图像。保留原始现场照片，截图和设备日志可能含有私人信息，勿提交到仓库。
