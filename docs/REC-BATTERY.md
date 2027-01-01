# 电量、亮度键与睡眠

电池、充电和温控始终由 Linux 管理。`yudi-bt power` 每 5 秒读取 `/sys/class/power_supply`，百分比、外接电源或充电状态变化时立即写入输入流，其余数值每分钟更新一次。`XnuInput` 收到第一份完整数据后发布 `XnuBattery`，它是标准的 `IOPMPowerSource`，菜单栏、系统设置和系统信息都从这里读取。没有数据时，macOS 仍把平板视为台式机。

| 内容 | 来源 |
| --- | --- |
| 百分比、是否充电、外接电源 | `capacity`、`status`、各电源的 `online` |
| 剩余时间 | 按满充容量和当前电流估算，以 5 分钟为单位，无法估算时显示正在计算 |
| 电压、电流、循环次数、温度、容量 | 电量计，仅供系统信息显示 |

格式见 [YudiPower.h](../source/xnulinux/kexts/XnuInput/YudiPower.h)，超出范围或不完整的一组会整组丢弃。

驱动从不报告电量危急。macOS 会因此睡眠，而 Linux 仍在运行，电量照样耗尽。低电量提醒由 macOS 按百分比给出。

**剩余 3% 且未接电源时，宿主让 macOS 正常关机。** 连续三次读数都满足条件后记录 `YUDI_POWER_LOW`，向输入流送一次 Shift 唤醒可能在睡眠的 macOS。约 15 秒后仍满足条件，记录 `YUDI_POWER_STOP`，写入 `/tmp/yudi-recovery-live/stop`，与音量键关机走同一流程。期间接上电源即取消。正常关机会结束所有程序，未保存的文稿以各程序自己的自动保存为准。离线用例通过，平板未测。

## 系统睡眠

闲置、苹果菜单的“睡眠”和 `pmset sleepnow` 现在会让 macOS 真正睡眠：程序停住，所有核心停在宿主中，`mach_absolute_time()` 停走。按键、触控板或鼠标按下、触摸屏幕和平板电源键会唤醒，电量上报和悬停的笔不会。按键留在输入流中，由系统据此判断有人在用，否则会立刻再次睡眠。

此前请求睡眠只会停住程序，没有下文，也无法恢复。原因和修改见 [0035](../source/xnulinux/xnu-patches/0035-linux64-system-sleep.patch)。`XnuCPU` 在全部核心注册后通知调度器。`xnu.ko` 的[输入读取](../source/xnulinux/fki-memory/sleep-input.patch)支持只查看不取走。三者须配套，旧 `xnu.ko` 会吞掉唤醒按键。

- **Wi-Fi 在睡眠时断开，唤醒后由系统重新连接。** 宿主在访客停止续约后约 1 秒收回连接。虚拟机中唤醒后约 0.01 秒驱动即报告断线，重新连接由 `airportd` 发起。它不在虚拟机内，所以 `BENCH_NAP=1` 刚唤醒时网页可能打不开，重新加入后正常。
- **Linux 没有随之挂起，** 省电来自 macOS 停止运行和熄屏。实际耗电待测。
- 不支持定时唤醒、合盖睡眠和休眠到磁盘。

2027-01-01 在 QEMU 中用真实的托管 XNU 测试，1、4、6 个核心各两轮，每轮墙上时间 23 秒，系统时钟只走 0.5 至 0.8 秒，唤醒后磁盘正确。连接 Wi-Fi 时睡眠，唤醒后重新连接用时 0.8 秒。其余场景回归通过。

### 平板实测与待办

2027-01-01，16 GiB 平板运行 `kit-1579ce06ba0c66a7`。执行 `pmset sleepnow` 后，XNU 进入系统睡眠约 24.87 秒。向访客输入流发送 Shift 后约 0.19 秒恢复显示。解锁后终端可用，电量和内存读数保持一致。未单测触摸唤醒、睡眠功耗或 Wi-Fi 重连。

**待办（暂缓）**　熄屏到 XNU 确认睡眠间隔约 30 秒。期间记录到一次 `PM notification timeout (pid 795, AMPLibraryAgent)`。XNU 的 `IOServicePM.cpp` 对每个登记的程序最多等待 `kMaxTimeRequested`，即 30 秒，到时未答复才打印这一行。两条记录相隔 29.81 秒，与此相符，延迟来自等待 `AMPLibraryAgent`。它为何不答复尚未确认。可先结束该进程再执行 `pmset sleepnow`，比较两次间隔。

| 宿主启动后（秒） | 事件 |
| ---: | --- |
| 472.66 | `YUDI_PANEL_SLEEP`，最后一帧为 3680 |
| 502.47 | `AMPLibraryAgent` 电源通知超时 |
| 502.68 | `linux64: system sleep` |
| 527.55 | `linux64: system wake` |
| 527.73 | `YUDI_PANEL_WAKE`，恢复到第 3681 帧 |

## 亮度键

同一程序监听带亮度键的键盘，直接调节面板背光，每按一次约六分之一，最低保留 0.5%。面板关闭时不处理。macOS 的亮度滑块尚未接通。

同一程序也监听平板电源键，按下时向输入流送一次 Shift。没有键盘时可用它唤醒 macOS，亮屏时没有其他作用。尚未实测。每个输入节点只打开检查一次，同名节点更换后再查。

2027-01-01，用户在同一版本上按键盘盖实体亮度键，确认屏幕亮度随按键变化。另一次软件测试向 `Xiaomi Consumer` 节点注入键码 224 和 225，背光请求为 204 → 170 → 204，KTZ8866 驱动记录为 173 → 144 → 173。该面板的 `actual_brightness` 始终为 0，不能用于判断调光结果。

## 电量日志

`*.power.log` 中的 `YUDI_POWER percent= online= charging=` 为每次状态变化，`YUDI_POWER_NO_BATTERY` 表示读不到电量计。`YUDI_POWER_STOP_FAILED` 表示关机请求没有写成，会重试。内核日志的 `XnuInput: battery` 表示 macOS 已收到。

2027-01-01，在 QEMU 中用真实的托管 XNU 核对了放电、充电、充满和错误数据四种电量情况。

同日实机 `YUDI_POWER percent=100 online=1 charging=1`，`XnuInput: battery 100 %`。菜单栏显示 100%、已接电源和充满，`pmset -g batt` 显示 `AC Power` 和内置电池。未拔线测试放电。
