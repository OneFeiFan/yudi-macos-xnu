# 独立启动时使用蓝牙

**开发候选，仿真测试通过，实机通信未通过。** 在橙狐里启动板载 QCA6490 的蓝牙，供 macOS 使用蓝牙键盘，并为小米焦点笔提供真实压感。只启用输入设备，没有音频、网络和文件传输。macOS 自带的蓝牙菜单不受影响，看不到这些设备。

2026-12-31，`kit-322a582ac8963370` 在平板上启动了 BlueZ，收到了 `YUDI_BT_READY`。3 Mbps 下约 15.6 秒内内核记录了 1,561 条 `hci0: Frame reassembly failed (-84)`。

同日，`kit-598d400d049dfebb` 恢复 Wi-Fi 启动后，蓝牙仍报告 `baud=3000000 awake=true`。宿主启动后第 108.12 至 748.42 秒内记录 63,905 次帧重组失败，平均每秒约 100 次，另有 13 次 HCI 命令发送超时。该次未导入配对记录，键盘和笔的蓝牙连接仍待实测。尚未确定错误原因，后续可按下文做一次低速对照。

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
| `pair`、`pair 地址` | 搜索、配对新的键盘或笔 |

须先在橙狐里解锁。启动后在 `/tmp/yudi-bt/radio.log` 中查找 `YUDI_BT_READY`。

**安卓里已配对的键盘和笔不需要重新配对。** 启动时从 `/data/misc/bluedroid/bt_config.conf` 导入输入设备的密钥，并使用同一个蓝牙地址，安卓中的配对不受影响。手机、耳机等不导入。安卓中后来重新配对的设备，先删除 `/data/adb/yudi-bt/state/` 下对应目录再启动。

## 串口休眠

2026 年 12 月 30 日的实机现象是固件加载成功，随后出现 H4 帧重组失败和命令超时，降到 115200 后仍然如此。原因在平板的 `msm_geni_serial.ko`，与速率无关：

1. 设备树为 `uart@894000` 设置了 `qcom,wakeup-byte = <0xfd>`。
2. 串口空闲后自动挂起。被唤醒时，驱动丢弃 `0xfd` 之前收到的所有数据，日志为 `dropping Rx data as wakeup byte not found`。
3. 本程序在参数表中关闭了芯片的带内休眠，芯片不会发送 `0xfd`。空闲后的应答因此整段丢失。

现在打开串口后立即发送 `0x54ed`，让驱动保持时钟，关闭前用 `0x54ee` 归还。`YUDI_BT_READY` 行的 `awake=true` 表示驱动接受了请求。**依据来自对该模块的反汇编。** [测试用串口](../tests/rec_bt_vm/uart/hs.c)按同样的规则休眠和丢弃，规则为空闲 150 毫秒挂起、唤醒后只从 `0xfd` 之后开始接收。原程序在其上丢失按键和笔压数据，修改后六项全部通过且没有丢失字节。测试没有出现“H4 帧重组失败”这一句，尚待实机确认。 若仍为 `awake=false`，先记录这一行再看其他现象。

## 串口降速对照

若固件成功加载后，内核才报告 H4 帧重组失败或命令超时，自动回退不会触发。在服务已停并已保存日志的情况下，可在启动时指定一次低速对照。

~~~sh
YUDI_BT_ARGS=--slow-only sh /data/adb/yudi-bt/yudi-bt.sh start
~~~

仅本次启动保持 115200。默认仍先尝试 3 Mbps，固件阶段失败后再尝试低速。记录 radio.log 里的 baud、hci0 状态及内核同一时段的帧错误和命令超时。仅出现 YUDI_BT_READY 不能判定通信正常。键盘、笔的自动连接和断线重连分别验收。

## 过程与依据

1. **供电**　通过已加载的 `btpower.ko`，命令 `0xbfad`。
2. **固件**　从当前槽的 `bluetooth` 分区读取，不随工具分发。芯片报告版本和板号，据此选择 `hpbtfw21.tlv` 与 `hpnv21` 系列参数。下载顺序参照 Linux 的 [btqca.c](https://github.com/torvalds/linux/blob/master/drivers/bluetooth/btqca.c) 和原厂 HAL。参数表只改三项：地址、串口速率、关闭串口休眠。3 Mbps 不成功时重新上电，改用 115200。
3. **交给内核**　`ttyHS0` 挂上 H4 协议后出现 `hci0`，其余由 BlueZ 5.72 处理。来自 Ubuntu 24.04 的原版软件包，[逐个锁定摘要](../tools/boot-menu/bluetooth/ubuntu-arm64.sha256)。
4. **键盘**　以蓝牙总线的输入设备出现，[显示程序](../tools/boot-native/keyboard-hotplug.h)原本就支持。
5. **压感**　焦点笔以 5 号报告发送压力，见 [xiaomi-sheng-thp](https://github.com/ianchb/xiaomi-sheng-thp)。本机 `nt36532_touch.ko` 的 `/dev/mipp_pen0` 正好接收 5 号报告，原样转交，由驱动与屏幕坐标合并。笔连接和断开时，经 `/dev/xiaomi-touch` 设置触控模式 20，与安卓相同。

配对密钥的字节顺序取自 AOSP：低功耗密钥原样使用，经典蓝牙密钥需要倒序。

## 离线验证

```bash
sudo python3 -IB tests/test_rec_bluetooth.py
```

在虚拟机中用一个芯片模型逐字节核对固件下载、参数修改和串口速率，再接到 `btvirt`。覆盖板号与型号选择、缺少固件、高速失败后降速、两种低功耗密钥、笔压感逐字节送达、中途断开后压力归零、自动重连、停止与重启、键盘按键。环境中没有 `/etc/passwd` 和内核加密套接字，与橙狐一致。用官方 OS3.0.6.0 的固件文件也跑过一次。

仍需实测与 Wi-Fi 同时工作、两台设备同时连接、触控驱动对模式 20 和压力报告的响应，以及经典蓝牙键盘连接。仿真工具只支持一条加密链路。

## 笔压如何到达 macOS

标准 HID 笔在 macOS 上没有压力。WindowServer 把数字化仪事件的压力当作 0 到 65535 的整数读取，苹果的 HID 驱动填入的却是 0 到 1，取整后为 0。[苹果开发者论坛](https://developer.apple.com/forums/thread/845787)有反汇编和苹果工程师的确认，编号 FB24785043。

`XnuInput` 因此不再把笔描述为 HID 设备，改由 `XnuPen` 直接派发笔事件，压力为 0 到 65535，倾斜为 -32767 到 32767。换算在 [YudiPenEvent.h](../source/xnulinux/kexts/XnuInput/YudiPenEvent.h)。2026 年 12 月 31 日在 QEMU 中的 26B123 内核上，压力输入 1000、8192、16383、9000 依次得到 4000、32769、65535、36001。

- **平板与应用尚未验证。** 论坛中有人在 27.3 上看到笔事件带压力，但同一位置的鼠标拖动事件压力仍为 0。只读取拖动事件的应用可能仍然没有压力。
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
