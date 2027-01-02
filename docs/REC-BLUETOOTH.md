# 独立启动时使用蓝牙

**实机已通过唤醒、扫描和焦点笔连接测试。** 在橙狐里启动板载 QCA6490 的蓝牙，供 macOS 使用蓝牙键盘，并向触控驱动转发小米焦点笔的压力报告。默认方式只启用输入设备，没有音频、网络和文件传输，macOS 的蓝牙开关与它无关。[另一种方式](#交给-macos-自己的蓝牙)把芯片交给 macOS，在 26B123 上尚不能正常开启。

2026-12-31，`kit-322a582ac8963370` 在平板上启动了 BlueZ，收到了 `YUDI_BT_READY`。3 Mbps 下约 15.6 秒内内核记录了 1,561 条 `hci0: Frame reassembly failed (-84)`。

同日，`kit-598d400d049dfebb` 恢复 Wi-Fi 启动后，蓝牙仍报告 `baud=3000000 awake=true`。宿主启动后第 108.12 至 748.42 秒内记录 63,905 次帧重组失败，平均每秒约 100 次，另有 13 次 HCI 命令发送超时。该次未导入配对记录，键盘和笔的蓝牙连接仍待实测。每秒 100 次与[芯片休眠](#芯片休眠)时的唤醒间隔一致。

2027-01-01，`5ef7dfb1`。焦点笔保持配对，连续约 129 秒没有蓝牙链路和笔输入节点。取回后链路自动恢复，约一秒内出现 HID 节点。笔尖点击使设置切到电池页。此时在设置中打开蓝牙，控制中心仍显示关闭，宿主却能使用笔。触点键盘断开约 75 秒后的恢复另计，蓝牙键盘尚未做这一项。

## 使用

桌面包提供 `rec/yudi-bt` 和 `rec/yudi-bt.sh`。BlueZ、D-Bus 等运行依赖需另外安装到 `/data/adb/yudi-bt/run`。首次安装可使用下方源码构建的目录，已有配置时保留 `state/`。核对独立分发包时按其 `SHA256SUMS` 逐项检查，桌面包内的程序使用仓库指定的 Go 版本从源码生成。

```bash
python3 tools/boot-menu/bluetooth/bundle.py out/yudi-bt
adb push out/yudi-bt /data/adb/
adb shell sh /data/adb/yudi-bt/yudi-bt.sh start
```

| 命令 | 作用 |
| --- | --- |
| `start`、`stop`、`status` | 启动、停止、查看已配对和已连接的设备 |
| `run` | 供 init 使用的常驻模式 |
| `reconnect-pen` | 扫描并尝试回连唯一一支已配对、受信任且未禁用的焦点笔 |
| `pair`、`pair 地址` | 搜索、配对新的键盘或笔 |

须先在橙狐里解锁。启动后在 `/tmp/yudi-bt/radio.log` 中查找 `YUDI_BT_READY`。

**安卓里已配对的键盘和笔不需要重新配对。** 启动时从 `/data/misc/bluedroid/bt_config.conf` 导入输入设备的密钥，并使用同一个蓝牙地址，安卓中的配对不受影响。手机、耳机等不导入。安卓中后来重新配对的设备，先删除 `/data/adb/yudi-bt/state/` 下对应目录再启动。

## 交给 macOS 自己的蓝牙

macOS 的 `bluetoothd` 除苹果芯片外，也能使用串口设备 `/dev/cu.BLTH` 上的标准控制器。宿主照旧负责供电、固件、串口与芯片休眠，不再启动 BlueZ，把完整的数据包交给 macOS。系统设置、控制中心与配对都是 macOS 自己的。

```text
bluetoothd → /dev/cu.BLTH → XnuBluetooth → /dev/xnu-bt → yudi-bt → 芯片
```

2027-01-02，`e5843ee3` 已按下方要求设置固件更新开关。宿主报告 `YUDI_BT_READY macos`，内核报告 `XnuBluetooth: controller ready`，串口存在，D14 通过。设置页短暂开启后关闭，控制中心仍显示关闭。系统报告地址为 `NULL`。`bluetoothd` 选择虚拟传输，日志有 13 次 `Failed to initialize transport VIRT` 和 `reason=633`。尚未确定选择该传输的原因。原生配对未测。切回橙狐后焦点笔自动重连。

在 macOS 已停止且橙狐已解锁时切换，下次启动生效。旧版独立脚本可能没有 `native` 命令，使用选中包的脚本。下面两条命令按目标模式选一条。

```sh
root=/data/adb/yudi-native
kit=$(sed -n 's/^revision=//p' "$root/active.conf")
bt="$root/releases/$kit/rec/yudi-bt.sh"
sh "$bt" native             # 查询模式
# sh "$bt" native on        # 交给 macOS
# sh "$bt" native off       # 换回橙狐，沿用安卓配对
```

首次使用前，在 macOS 终端执行一次。这是苹果提供的开关，跳过博通芯片专用的固件更新，否则 `bluetoothd` 会反复重启：

```sh
sudo mkdir -p /private/etc/bluetool && sudo touch /private/etc/bluetool/SkipBluetoothAutomaticFirmwareUpdate
```

- **设备要在 macOS 里重新配对。** 平板使用另一个蓝牙地址，不会覆盖安卓的配对。只能记住一台主机的设备，配对后需回安卓重配。
- **焦点笔**的压感和两个侧键由宿主从数据包中取出，转给触控驱动，不交给 macOS。报告编号在配对时从笔的服务描述中得到，存入 `state/pen.json`。
- `XnuBluetooth` 在芯片就绪前不向系统登记，未切换时 macOS 与之前相同。

`QbtTty.c`、`ErhaiBtHciShim.h` 等五个文件原样取自 onepluspad-2pro-macos，出处见 [UPSTREAM](../source/xnulinux/kexts/XnuBluetooth/UPSTREAM)。上游在 27.3 上使用未修改的 `bluetoothd`，这里是 27.2（26B123）。虚拟机没有 macOS 用户态，耳机与通话尚未实测。

**已验证。** 真实 XNU 在虚拟机中打开串口、复位、读取地址，2,000 个数据包往返一致，约 18 Mbit/s，芯片重启后可恢复。平板所用的 KC 结果相同。真实的 `yudi-bt` 与模拟芯片走完复位、加密和服务发现，压感逐字节到达触控驱动。BlueZ 工作时旁听得到的压感，与内核 `hidraw` 的内容一致。

## 进程意外退出

桌面启动时运行 `yudi-bt.sh keep`。它先执行 `start`，之后每 3 秒检查 `radio`、`dbus` 和 `bluetoothd`。缺少任何一个时记录 `YUDI_BT_LOST` 和两份日志的末尾，给芯片断电后重新启动，成功记录 `YUDI_BT_RESTARTED`。每次会话最多 3 次。手动 `stop` 或 XNU 模块卸载后退出，不再拉起。此前没有进程负责发现这种情况，蓝牙会一直停到下次启动。

2027-01-01 在虚拟机中用 OS3.0.6.0 官方包 `bluetooth` 分区的固件验证：分别强制结束 `bluetoothd` 和 `radio`，键盘都能恢复连接。键盘主动断开 2 秒和 20 秒后也会自动回连，按键正常。该次采用模拟芯片。

2027-01-01，平板 `1d100e9b` 的看护程序在两个进程分别退出后均恢复服务。`bd791bc2` 在系统设置打开蓝牙时，控制中心仍显示关闭，设备列表为空。恢复开关原状后，macOS 系统报告 `BCM_4350C2` 关闭，BlueZ 仍报告板载控制器开启、焦点笔已连接。`5ef7dfb1` 冷启动后同样观察到两处界面显示关闭、宿主连接焦点笔。进程恢复、实体输入和 macOS 开关同步需分别判定。

## 焦点笔回连

`kit-a3f62a887e151f05` 在已有的笔节点轮询里观察两路磁吸状态。只在缺少 HID 节点时取样，首次读数建立基线，之后吸附或取下才触发一次限时回连。不会重复扫描或另行配对。2026 年 12 月 31 日实机记录了 `stage=connect`、`YUDI_PEN_CONNECTED Focus Pen`、`stage=hid`，可以读到笔的电量。宿主控制器由 BlueZ 持有，访客得到输入事件。macOS 的蓝牙设置和控制中心可能显示不同状态，系统报告的控制器地址为 NULL。它们尚不能管理宿主蓝牙。

从当前包执行 `sh rec/yudi-bt.sh reconnect-pen`，扫描期间取下笔并唤醒。蓝牙已连接时直接检查输入节点。否则低功耗扫描 10 秒，若仍未连接则发起一次限时 12 秒的连接请求。命令不新建配对，不改信任状态。日志的 `stage=hid` 只表示连接和笔的 HID 节点都出现了，笔压和侧键仍需实测。

2026-12-31，`kit-9bbda7c71ec6f3b5` 复用此前的蓝牙服务。BlueZ 只列出一支已配对的焦点笔。按需回连后仍未连接，另一次 66 秒扫描也没有收到该笔的广播。现场无人唤醒笔，无法判定唤醒后的连接结果。本次启动至关机前未发现 HCI 组帧错误或超时。命令的自动连接、主动回连、连接超时、缺少 HID 和信任状态变化已用模拟 BlueZ 回执验证。

## 芯片休眠

**2026-12-31 实机。** 停止旧版常驻服务，确认新包 `kit-b472c9ff863c6538` 的蓝牙进程摘要为 `f0979a34`。3 Mbps 下，首次扫描发现 3 台设备，空闲后再次扫描发现 2 台。从本轮启动至返回橙狐约 6 分钟，H4 组帧错误、HCI 超时均为 0，最后一次计数为 `wakes=10 calls=32 silent=0 broken=0`。只统计本轮时间段，日志首部带有上轮内核记录。焦点笔已配对并受信任，主动回连后仍为 `Connected: no`。

2026 年 12 月 31 日的实机日志中，`awake=true` 表示宿主串口驱动接受了保持时钟的请求。前一批命令成功，空闲后从 `0x0c56` 起出现超时，随后约每 10 毫秒出现一次 `Frame reassembly failed (-84)`。

[测试模型](../tests/rec_bt_vm/inside.py)模拟芯片在空闲后进入休眠。宿主发送 `0xfd` 唤醒芯片。芯片有数据要发时，每 10 毫秒发一次 `0xfd`，直到收到 `0xfc`。内核的 H4 协议无法直接识别这些控制字节。补丁作者报告，使用这个模型时，原程序的首个失败命令同样是 `0x0c56`。

[link.go](../tools/boot-menu/bluetooth/link.go) 在物理串口处理握手，通过虚拟终端向内核转发完整 H4 包。固件补丁运行后再次读取板号，以便在引导阶段只读到 0 时选择正确的参数文件。

启动后第 5 秒、此后每分钟计数变化时以及退出时，查看 `radio.log` 中的 `YUDI_BT_LINK`。

| 字段 | 含义 |
| --- | --- |
| `wakes` | 成功唤醒芯片的次数，应大于 0 |
| `calls` | 芯片唤醒平板的次数 |
| `silent` | 唤醒十次仍无应答，应为 0 |
| `broken`、`first` | 不属于任何数据包的字节数和前 16 个，应为 0 和空 |

`YUDI_BT_BONDS` 中，`kept` 是以前已导入的设备，`android` 是安卓中的全部配对，`input` 是其中的键盘和笔。

## 串口休眠

2026 年 12 月 30 日的实机在固件加载后出现帧重组失败和命令超时，降到 115200 后仍能复现。当时核对了平板串口驱动 `msm_geni_serial.ko` 的休眠行为。

1. 设备树为 `uart@894000` 设置了 `qcom,wakeup-byte = <0xfd>`。
2. 串口空闲后自动挂起。被唤醒时，驱动丢弃 `0xfd` 之前收到的所有数据，日志为 `dropping Rx data as wakeup byte not found`。
3. 旧程序尝试在参数表中关闭芯片带内休眠。新版启用该握手，同时保持宿主串口时钟，让程序可以接收芯片的唤醒请求。

打开串口后发送 `0x54ed`，关闭前用 `0x54ee` 归还时钟引用。[测试用串口](../tests/rec_bt_vm/uart/hs.c)按驱动行为模拟空闲 150 毫秒后挂起。旧版曾通过该串口模型的六项测试，但实机在 `awake=true` 时仍出现 H4 帧错误。

## 串口降速对照

若固件成功加载后，内核才报告 H4 帧重组失败或命令超时，自动回退不会触发。在服务已停并已保存日志的情况下，可在启动时指定一次低速对照。

~~~sh
YUDI_BT_ARGS=--slow-only sh /data/adb/yudi-bt/yudi-bt.sh start
~~~

仅本次启动保持 115200。默认仍先尝试 3 Mbps，固件阶段失败后再尝试低速。记录 radio.log 里的 baud、hci0 状态及内核同一时段的帧错误和命令超时。仅出现 YUDI_BT_READY 不能判定通信正常。键盘、笔的自动连接和断线重连分别验收。

## 过程与依据

1. **供电**　通过已加载的 `btpower.ko`，命令 `0xbfad`。
2. **固件**　从当前槽的 `bluetooth` 分区读取，不随工具分发。芯片报告版本和板号，据此选择 `hpbtfw21.tlv` 与 `hpnv21` 系列参数。下载顺序参照 Linux 的 [btqca.c](https://github.com/torvalds/linux/blob/master/drivers/bluetooth/btqca.c) 和原厂 HAL。参数表设置地址、串口速率和带内休眠。3 Mbps 不成功时重新上电，改用 115200。
3. **交给内核**　在虚拟终端挂上 H4 协议后出现 `hci0`，其余由 BlueZ 5.72 处理。来自 Ubuntu 24.04 的原版软件包，[逐个锁定摘要](../tools/boot-menu/bluetooth/ubuntu-arm64.sha256)。
4. **键盘**　以蓝牙总线的输入设备出现，[显示程序](../tools/boot-native/keyboard-hotplug.h)原本就支持。
5. **压感**　焦点笔以 5 号报告发送压力，见 [xiaomi-sheng-thp](https://github.com/ianchb/xiaomi-sheng-thp)。本机 `nt36532_touch.ko` 的 `/dev/mipp_pen0` 正好接收 5 号报告，原样转交，由驱动与屏幕坐标合并。笔连接和断开时，经 `/dev/xiaomi-touch` 设置触控模式 20，与安卓相同。

配对密钥的字节顺序取自 AOSP：低功耗密钥原样使用，经典蓝牙密钥需要倒序。

## 离线验证

本轮通过 8 项 Go 测试及竞态检测。单独用 Linux 虚拟终端检查 `0x0c56`、双向唤醒、分段接收、包内控制字节透传和停止，得到 `wakes=1 calls=1 silent=0 broken=0`。下列完整 BlueZ 虚拟机用例尚未在本轮运行。

```bash
sudo python3 -IB tests/test_rec_bluetooth.py
```

在虚拟机中用一个芯片模型逐字节核对固件下载、参数修改和串口速率，再接到 `btvirt`。覆盖板号与型号选择、缺少固件、高速失败后降速、两种低功耗密钥、笔压感逐字节送达、中途断开后压力归零、自动重连、停止与重启、键盘按键。环境中没有 `/etc/passwd` 和内核加密套接字，与橙狐一致。用官方 OS3.0.6.0 的固件文件也跑过一次。

新版已同时连接 Wi-Fi 和焦点笔。仍需实测两台蓝牙设备同时连接、触控驱动对模式 20 和压力报告的响应，以及经典蓝牙键盘连接。仿真工具只支持一条加密链路。

## 笔压如何到达 macOS

标准 HID 笔在 macOS 上没有压力。WindowServer 把数字化仪事件的压力当作 0 到 65535 的整数读取，苹果的 HID 驱动填入的却是 0 到 1，取整后为 0。[苹果开发者论坛](https://developer.apple.com/forums/thread/845787)有反汇编和苹果工程师的确认，编号 FB24785043。

`XnuInput` 因此不再把笔描述为 HID 设备，改由 `XnuPen` 直接派发笔事件，压力为 0 到 65535，倾斜为 -32767 到 32767。换算在 [YudiPenEvent.h](../source/xnulinux/kexts/XnuInput/YudiPenEvent.h)。2026 年 12 月 31 日在 QEMU 中的 26B123 内核上，压力输入 1000、8192、16383、9000 依次得到 4000、32769、65535、36001。

- **平板已验证落笔和移动，应用压感仍待验证。** 论坛中有人在 27.3 上看到笔事件带压力，但同一位置的鼠标拖动事件压力仍为 0。只读取拖动事件的应用可能仍然没有压力。
- **后备方式。** 启动参数 `yudi_pen_hid=1` 恢复原来的 HID 笔，此时只有位置和按键。

## 焦点笔的侧键

yudi 的触摸屏驱动没有枚举 `BTN_STYLUS`，侧键只经蓝牙到达，为输入报告 2，按住时是一个键盘用法，松开为 0。依据是两个开源实现，本仓库只采用协议事实，没有复制代码：

- [yym108/xiaomi-pad-7-pro-mainline-linux](https://github.com/yym108/xiaomi-pad-7-pro-mainline-linux) 的 `focus_pen_ble.py`，GPL-2.0。
- [Allenwdk/NativeFocusPenPro](https://github.com/Allenwdk/NativeFocusPenPro) 的 `UkePenBle.h`，BSD-2-Clause-Patent。

| 用法 | 现在的结果 |
| --- | --- |
| 0x4e，Page Down | 笔的第一侧键，macOS 中为第二按钮 |
| 0x4b，Page Up | 笔的第二侧键 |
| 0x6e，F19 | 仍为键盘按键，可在 macOS 中设为快捷键 |

`yudi-bt` 把按住的键写入 `/tmp/yudi-pen-keys`，[pen-evdev.h](../tools/boot-native/pen-evdev.h) 把它并入每一帧笔数据，同时用 `EVIOCSKEYCODE_V2` 让内核不再把前两个键当作翻页键。虚拟机测试已通过，**用法对照来自其他机型，平板尚未验证**。

焦点笔 Pro 没有侧键，用握压、双击和滑动代替，其中握压也是 F19。NativeFocusPenPro 在连接后还有一段 17 步的无线配置，参数针对小米平板 7。yudi 是否需要、参数是否相同都没有依据，因此没有加入。
