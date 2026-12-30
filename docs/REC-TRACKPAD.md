# 键盘保护套触控板与蓝牙鼠标

**开发候选，虚拟机测试通过，尚未在平板上运行。** 在[原装键盘识别](../tools/boot-menu/keyboard-dock/stage.py)之上，让保护套的触控板控制 macOS 指针。蓝牙和 USB 鼠标走同一条路径。需要重编显示程序和桥接程序，不需要重编 KC。

| 手势 | 作用 |
| --- | --- |
| 单指滑动 | 移动指针，越快走得越远 |
| 轻点、按下 | 左键。双指为右键 |
| 轻点后再按住滑动 | 拖动 |
| 双指滑动 | 像素级滚动，抬手后有惯性，再次触碰即停。方向随 macOS 的“自然滚动”设置 |
| 三指上、下、左、右 | Control 加方向键：调度中心、应用窗口、切换桌面 |

打字后 0.3 秒内落下的手掌不算手势，按住 Command 等修饰键不受影响。搭在边上的拇指不会变成滚动。双指缩放未实现。

## 依据

- 触控板规格取自 `nanosic_driver.ko`（OS3.0.6.0，`d87f6340`）内的 HID 描述符：124 × 68 毫米，2880 × 1800，最多三指，独立按键。设备为 `0006:15D9:00A1`。驱动另外创建的 `00A2` 鼠标重复同样的动作，不打开。
- macOS 端的 [XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp) 已支持带阶段的高精度滚动，原桥接程序只传粗粒度竖向滚轮。[bridge-scroll.h](../tools/boot-menu/trackpad/bridge-scroll.h) 把手势的开始、进行和结束补上。
- 指针速度、滚动倍率和惯性是按尺寸推算的初值，需要实机调整，集中在 [trackpad.h](../tools/boot-menu/trackpad/trackpad.h)。

## 构建

```bash
python3 -IB tools/boot-menu/trackpad/stage.py out/rec-trackpad
python3 -IB tools/boot-menu/trackpad/bridge.py KIT ANLAND VULKAN out/rec-trackpad-bridge
```

前者输出显示程序，已包含原装键盘、手写笔和辅助功能。后者在[带电量与唤醒支持的实装版桥接程序](../tools/boot-menu/power-wake/stage.py)上加入滚动，三个输入与原流程相同：配套运行包、Anland 仓库和 Vulkan 头文件。原桥接源文件不改动。两者须一起更换：只换显示程序时，只有粗粒度的竖向滚动。

## 离线验证

```bash
sudo python3 -IB tests/test_rec_pointer.py
```

虚拟机中用上述真实描述符建立键盘套，依次经过 Linux 的 HID 与 evdev、显示程序的完整主循环、从源文件截取的桥接分支和 XnuInput 事件处理，核对 macOS 会收到的按键、指针与滚动。显示程序带内存错误检查运行。

**未验证：** 实机手感、误触程度和上报频率。真实 macOS 对惯性的观感。
