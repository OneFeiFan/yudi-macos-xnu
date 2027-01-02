# 上机前测试

在虚拟 ARM 机器中运行本仓库的托管 macOS 内核、苹果原厂 26B123 驱动和本仓库的驱动。改动驱动后先运行一次，通过后再装到平板。

~~~sh
export STOCK=/path/to/kernelcache-26B123.bin   # 解压后的内核集合，仅首次搭建需要
export STATION=/path/to/station                # tools/boot-menu/wifi/build.sh 的输出
sudo -E python3 tools/bench/bench.py setup     # 首次搭建，可中断后继续
sudo -E python3 tools/bench/bench.py run       # 运行全部场景
~~~

`setup` 在一台单核的 x86-64 Linux 上用时约 40 分钟，需要约 5 GB 空间，全部来自公开下载，`STOCK` 和 `STATION` 除外。先运行 `setup tools` 可列出缺少的软件。原有四个场景合计约 7 分钟，内存场景单独计时。

也可以只运行一个场景，如 `run wifi`。每次都会重新编译当前代码中的驱动。结果为 `PASS` 或 `FAIL`，失败时列出缺少的结果、内核崩溃原因和涉及的函数，退出码为 1。`bench.py where 地址` 可将内核地址换成函数名。

| 场景 | 内容 |
| --- | --- |
| `wifi` | 开放、WPA2、WPA3、错误密码、直接切换、断开重连、被热点踢下线。每次都从 `en2` 取得地址并打开网页，并持续在线 90 秒 |
| `input` | 键盘、鼠标、触控板滚动、焦点笔的位置、压力、倾斜和侧键，检查苹果输入系统解析出的事件 |
| `share` | 用苹果 NFS 客户端挂载共享文件夹并读写，检查 700 MB 内存、正常关机和模块卸载 |
| `disk` | 4096 与 512 字节扇区的读写、盘尾、越界、落盘，并在宿主端核对内容 |
| `memory` | 1 GiB 内存中写入 1.6 GiB 并读回，检查内存压缩能否工作。`BENCH_WANT` 可改变写入量 |
| `sleep` | 两次系统睡眠，每次 20 秒以上。检查程序停住、系统时钟停走、电量上报不唤醒、按键唤醒、唤醒后磁盘内容正确。`BENCH_CPUS=6` 改变核心数，`BENCH_AMP=1` 按平板的八核大小核分组运行 |
| `sound` | 代替 CoreAudio 插件写入两段已知波形，宿主逐帧核对。检查单一读取者和模块卸载 |

本地 QEMU 6.2 的 `max` 处理器默认启用 KPTI。如果日志先出现 `kernel page table isolation is on; the foreign window is not supported`，随后出现 `no L1 table for the top window`，说明 FKI 在 XNU 启动前已停止。本轮只给断网虚拟机的 Linux `-append` 临时追加 `kpti=off` 后完成 `memory` 验证。电脑系统、平板和默认命令行均保持原配置。

## 哪些是真实的

- 真实：托管 XNU、苹果的 IO80211、Skywalk、IOHIDFamily、NFS、存储框架，本仓库的驱动、`xnu.ko`、无线服务和网络程序，以及平板同源的 5.10.272。
- 模拟：处理器、无线网卡（`mac80211_hwsim`）、热点（`hostapd`）、磁盘和输入来源。
- 没有：macOS 系统盘和桌面、CoreAudio、Adreno 显卡、蓝牙芯片、触摸屏、键盘保护套、扬声器和摄像头。这些只能在平板上验证。
- Linux 内核经过裁剪，用 GCC 编译，没有 LTO、CFI 和 MODVERSIONS。

第一个用户进程由 [guest](guest/) 中的小程序担任，它代替 `configd` 命名网卡，代替 `airportd` 和 `IPConfiguration` 连接热点和获取地址。虚拟机按执行的指令计时，电脑较慢不会触发两边的时限，重复运行结果一致。

## 如何确认测试有效

2026 年 12 月 31 日，用同一命令测试提交 `08bd9d4`，得到以下失败，与平板记录或代码分析一致：

- `disk`、`input`：`XnuDisk` 在 4096 整数倍大小的磁盘上使宿主内核崩溃。
- `input`：单独修复上一项后，焦点笔没有压力和倾斜事件。
- `wifi`：同样修复磁盘后，`en2` 没有地址，约 66 秒后离网，再次连接显示 `previous-bsd`。

另将接收包的 `prepare(nullptr, 0, 0)` 改回传入 `rxComplete`，`wifi` 在 `IOSkywalkPacketQueue::bufferCompletion` 发生 panic，与平板上 `ed4b68f1` 的故障相同。

同日从零搭建一次，在提交 `5ba6ae4` 的内核与驱动加上本轮改动后，四个场景以及关闭“私有 Wi-Fi 地址”的 `wifi` 均通过。

`BENCH_RUSH=1` 让宿主的无线状态定时丢失，并在各种时机连续切网，`BENCH_NAP=1` 让 `wifi` 在连接后睡眠，唤醒后重新连接并打开网页。

`BENCH_PRIVATE=0` 使用关闭“私有 Wi-Fi 地址”的方式连接，`BENCH_WATCH=40` 将在线时间延长到约 3 分钟。
