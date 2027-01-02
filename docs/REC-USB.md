# USB 设备交给 macOS

插到平板上的设备由 macOS 自己的驱动使用，宿主只搬运数据包。**虚拟机已通过，平板仍待插盘验证。** `e5843ee3` 已记录 `YUDI_USB_READY`。枚举、往返校验、速度、推出与重插仍待实测。

```text
U 盘 → 宿主的 USB 控制器 → xnu-usb → /dev/xnu-usb → XnuUsb → 苹果的 AppleUSBVHCI 与各类设备驱动
```

`XnuUsb` 与 `xnu-usb` 原样取自 [xnulinux](https://github.com/AFK-surf/xnulinux)，出处见 [UPSTREAM](../source/xnulinux/kexts/XnuUsb/UPSTREAM)。上游的字节通道要改 XNU，这里由 [channel.cpp](../source/xnulinux/kexts/XnuUsb/channel.cpp) 接到 `xnu.ko` 的[通用线路](../source/xnulinux/fki-memory/wire-host.h)上，XNU 不变。

## 使用

桌面启动时自动运行 [yudi-usb.sh](../tools/boot-menu/usb/yudi-usb.sh)。插上设备即交给 macOS，拔下即收回。**磁盘先在 macOS 中推出，再拔线。**

| 日志 | 含义 |
| --- | --- |
| `YUDI_USB_TAKEN` | 已交给 macOS |
| `YUDI_USB_REPLUG` | 设备以 USB 3 速度连接。已把接口限制到 480 Mbit/s，重新插拔后可用 |
| `YUDI_USB_LEFT` | 设备已拔下 |

## 限制

- 一次一个设备。经集线器连接时取第一个。
- 最高 480 Mbit/s，USB 3 设备按 USB 2 工作。
- 没有等时传输，USB 声卡和摄像头不能用。
- 接口用于外接设备时，电脑的 ADB 会断开。查看日志可改用[共享文件夹](REC-SHARE.md)或拔下后重连。
- KC 保留了集线器、存储、键鼠、手机网络共享和常见网卡的苹果驱动。其他设备能枚举，但没有驱动。

## 构建

`XnuUsb.cpp` 与 `channel.cpp` 一同编译，`-I` 加上其目录、`kexts/include` 和 `xnu-patches/include`，是 [native-kc.py](../tools/gpu-native/build/native-kc.py) 的最后一个参数。宿主程序放入装配输入的 `service/xnu-usb`：

```sh
aarch64-linux-gnu-gcc -O2 -static -o xnu-usb tools/boot-menu/usb/xnu-usb.c
```

## 离线验证

`python3 tools/bench/bench.py run usb` 在虚拟机里用 Linux 的模拟控制器插入 32 MiB 的 U 盘。真实 XNU 通过苹果驱动枚举它，读 16 MiB 逐字核对，读 200 个单独的块，写一块并从宿主核对，再拔出。平板所用的十驱动 KC 结果相同。模拟环境的速度不能代表平板。
