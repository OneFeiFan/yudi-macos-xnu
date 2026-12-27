# yudi Recovery 原生显示消费者

这是独立启动实验的屏幕端。它直接回应现有 B13 `display-bridge` 使用的 Anland 协议，无需 Android Activity、SurfaceFlinger 或另一个显示守护进程。仍需要 Linux、KGSL、显示和输入驱动、配套的访客与宿主程序。尚未验证实机输出。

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

* `YUDI_NATIVE_READY` 表示通过 KMS TEST_ONLY 并开始监听。让已有显示桥以相同路径连接。握手限制同 UID，且本次仅接受一个生产端。
* 两个线性 XBGR8888 目标直接共享给桥。显示桥通过一次 GPU blit 写入其中一个目标。消费者只映射 4 字节索引，不映射像素。等待同步文件成功后调用阻塞式原子提交，旧目标退出扫描后才重新派发。无围栏的心跳只允许复用已经初始化的目标。
* `YUDI_NATIVE_FLIP serial=N slot=S done_ns=T fenced=F` 在首个成功翻转以及距上次记录满 5 秒后的下一次翻转输出。`serial` 是本进程的 KMS 计数，与访客帧号无关。`fenced=1` 包括初始化清屏和绘制，`fenced=0` 表示已初始化缓冲的空闲复用。
* 判定首张共享帧上屏时，先核对本次显示桥状态与 `.frames.csv` 中对应 `shared,1,0` 行，再要求本次仍存活的消费者有 `done_ns` 严格大于该行 `boottime_ns` 的记录。两端使用 `CLOCK_BOOTTIME` 纳秒。桥在发送后记时，消费者在阻塞式 KMS 成功后、发放下一个 eventfd 令牌前记时。每次只派发一个令牌，因此先前的清屏时间必然早于后续共享帧的发送。如果消费者先于桥取到时间，等下一次心跳或翻转记录。这个顺序验证了提交完成，仍需实机检查画面内容及交互。
* yudi 原生 DSI 面板为 2880×1800。按[设备树](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/BoardConfig.mk#L138)和橙狐 270 度坐标公式转换首指触摸。暂不处理多指手势、音频及设备热插拔。
* 双音量键同时按下时打印一次 `YUDI_NATIVE_STOP_REQUEST`，保持原进程直到宿主安排退出。正常停机后先停止桥，再终止消费者，等待进程退出并由橙狐接回 DRM 和输入。连接断开、围栏错误或提交失败时消费者解除图层并退出，启动器需另外确认 XNU 和生产端已经停妥。
* 必须实测板上 DRM master 交接、单/双/四平面 TEST_ONLY 与实际提交、图像格式和跨度、同步文件、触控、背光和关闭后恢复。不能由主机测试推定硬件支持。
