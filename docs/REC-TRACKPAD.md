# 键盘保护套触控板与蓝牙鼠标

**2027-01-02，`e5843ee3` 通过实体触控板手势测试。** 原生指针在移动和停下后均可见。单指移动、轻点、按下、双指滚动和三指切换桌面正常。Safari 双指张开后保持放大，捏回时记录峰值 3 倍、当前 1 倍。系统设置识别了触控板，本轮临时打开轻点，测后恢复。包含模拟输入的累计采样为 `YudiFrames=1473`、`YudiFramesRefused=0`。

## 手势交给 macOS

下面的手势表是旧方式：宿主先判断手势，再告诉 macOS 滚动或按键，所以没有双指缩放。现在宿主只转发每根手指的位置，[XnuTrackpad](../source/xnulinux/kexts/XnuInput/XnuTrackpad.h) 以苹果内置触控板的身份交给系统，缩放、旋转、切换页面和系统设置里的触控板选项都由 macOS 处理。

设备描述与数据打包取自 [xiaomi-pad6max-macos](https://github.com/a414339491-source/xiaomi-pad6max-macos)，BSD-2-Clause-Patent，[出处与比对](../source/xnulinux/kexts/XnuInput/trackpad/UPSTREAM)另记。

- 默认使用新方式。建立 `/data/adb/yudi-trackpad-classic` 后，下次启动 macOS 换回旧手势，删除即恢复。
- 日志里 `YUDI_TRACKPAD_NATIVE` 与 `YUDI_TRACKPAD_CLASSIC` 表示当前方式。
- `ioreg -r -c XnuTrackpad` 的 `YudiFrames` 是系统收下的帧数，`YudiFramesRefused` 应为 0。
- 轻点、三指手势等默认是否开启由 macOS 决定，在系统设置的触控板页调整。
- 宿主接管的蓝牙鼠标仍按屏幕位置移动，与触控板交替使用时指针可能跳动。[原生蓝牙](REC-BLUETOOTH.md#交给-macos-自己的蓝牙)目前无法验证鼠标。

**已验证。** 真实 XNU 中，苹果的 `AppleMultitouchTrackpadHIDEventDriver` 认领设备并建立 `AppleMultitouchDevice`，读到 104 × 65 毫米的尺寸，所有帧均接收。四角、中心、双指张开、五指和按键，从 evdev 到苹果的帧逐项核对。手势由 macOS 用户态识别，只能在平板上确认。

在[原装键盘识别](../tools/boot-menu/keyboard-dock/stage.py)之上，让保护套的触控板控制 macOS 指针。蓝牙和 USB 鼠标走同一条路径。仅更新输入手势时重编显示程序和桥接程序。更新原生指针通道时还要重建含 XnuDisplay 的 KC。

| 手势 | 作用 |
| --- | --- |
| 单指滑动 | 移动指针，越快走得越远 |
| 轻点、按下 | 左键。双指为右键 |
| 轻点后再按住滑动 | 拖动 |
| 双指滑动 | 像素级滚动，抬手后有惯性，再次触碰即停。方向随 macOS 的“自然滚动”设置 |
| 三指上、下、左、右 | Control 加方向键：调度中心、应用窗口、切换桌面 |

打字后 0.3 秒内落下的手掌不算手势，按住 Command 等修饰键不受影响。搭在边上的拇指不会变成滚动。双指缩放未实现。

## 原生指针为什么消失

`kit-a3f62a887e151f05` 在 Finder 和 Dock 都能移动、悬停并命中。单独送入绝对坐标也能复现箭头消失。键盘盖、焦点笔和 Safari 画板都不是复现的必要条件。

在访客终端用下面两条命令观察。运行时移动指针，避免每次打字触发系统隐藏光标。坐标原点在左上角，AppKit 的 Y 轴方向与之相反。

```sh
osascript -l JavaScript -e 'ObjC.import("CoreGraphics"); for(let i=0;i<6;i++){console.log($.CGCursorIsVisible(), $.CGCursorIsDrawnInFramebuffer());delay(.5)}'
for i in 1 2 3 4 5 6; do IOMFBDiagnose -n external-0 -s | sed -n '11,20p'; sleep .5; done
```

- 原生指针可见标志为 1，画进主帧的标志为 0。显示器 `external-0` 的 UI0 是 1280 × 800 的桌面，UI1 是 128 × 128 的 BGRA 光标，每行 512 字节。打字触发隐藏时 UI1 消失。
- 暂停辅助箭头后，指针靠近右边缘时 UI1 左边界停在 1152，图像随移动更换。最后三次光标提交依次为 `UI0=0, UI1=12/8/3`，此时桌面仍在显示。这里的 0 表示这次没有提交新桌面，不能清掉原桌面。
- 旧版 [XnuDisplay](../source/xnulinux/kexts/XnuDisplay/XnuDisplay.cpp) 在 `program_hardware_gated` 把第 1 层送给 `updateCursor`。该函数只实现了 virtio-gpu 通道。[当前传输实现](../source/xnulinux/kexts/XnuDisplay/DroidVMVirtioGpu.h)的 `command` 返回 `kIOReturnNoDevice`，无法建立光标资源。固定共享模式只发布整屏表面。[显示桥](../source/graphics/display-bridge/mac-anland-fixed-shared.c)按桌面序号判断是否重画，收不到独立光标。

## 原生指针实机结果

`kit-402d47011376315b` 沿用同一工作盘。XnuDisplay 在退出启动控制台后，利用空闲启动帧缓冲和原有序号保护，发布 [UI1 图像、位置、显隐和序号](../source/xnulinux/kexts/XnuDisplay/CursorPlane.h)。[宿主显示程序](../tools/boot-menu/trackpad/cursor-plane.h)把 128 × 128 的预乘 BGRA 光标按面板比例放大到 288 × 288，使用两个独立的小缓冲轮换。只有光标变化时也能单独提交，无需把指针写入共享桌面。

实机 `YUDI_CURSOR_TEST_OK plane=110 size=288` 后收到连续的 `YUDI_CURSOR_FLIP`。登录后未启动辅助窗口，沿用系统的大号黄色指针。搜索框可见 I 形光标。用户确认实体触控板滑动时指针持续跟随，停下仍可见。主画面读回不包含独立硬件层，判断该层是否可见还需面板观察。

### 组合验收

同次启动使用[规定的 Safari 负载与实拍片段](VALIDATION.md)。使用源码重建并严格验签的 arm64 观测播放器 `6da9db15` 和重新编码的 Main10 片段 `5ccb1030`，保留历史验收工具的旧摘要。第一次前台播放和锁屏完成后，后台启动的播放器被遮挡，可见计数为零。该次不计成绩，仅在同一桌面补测解锁后的 90 秒和前台播放。

| 项目 | 结果 |
| --- | --- |
| Safari 150，多窗口缩放、最小化和恢复 | 240.01 秒，页面 3,797 帧，WebGL 2,503 帧，错误 0 |
| 第一次前台播放 | 22 秒自然结束，526 帧 3840 × 2160 x420 IOSurface |
| 动态锁屏、静置、唤醒、解锁 | 海浪在动，停在共享帧 11,163 后点屏恢复，解锁回桌面 |
| 解锁后 Safari 150 与第二次前台播放 | 90.02 秒，页面 1,564 帧，WebGL 1,040 帧，错误 0。视频 22 秒自然结束，528 帧 x420，播放中 WebGL 持续增长 |

首段开始至解锁后、以及补测窗口内共 9,509 个新呈现帧，全部为共享单拷贝。首段和重叠段的共享呈现分别为 18.15 和 32.01 帧/秒，帧间隔中位数和 P95 分别为 50/99、32/58 毫秒。按宿主进程时钟统计，图形进程分别占单核 3.4% 和 5.5%，加载 XNU 的进程为 66.4% 和 77.0%。[历史记录](DEVICE-20261212.md#帧时间cpu-和内存)的两个对应阶段为 3.54 和 12.16 帧/秒。系统、窗口操作和采样范围有变化，不能把差值归因于光标。上版指针包没有同条件组合成绩。

图形进程 RSS 最高 631.45 MiB，结束后回落至约 101 MiB。分配预算、页组拒绝和 KGSL 故障计数均未增加，未见实际分配失败或光标层回退。518 次资源采样中 14 次未取得完整 DMA-BUF 数量，不能据此给出准确的缓冲峰值。屏幕与共享源均已取样，缓冲式 CSV 不足以逐张配对。

普通告警单列。首段约第 38 秒，Safari 辅助窗口出现一次加载无响应提示，主页面继续更新，取消提示后可操作窗口。锁屏阶段 `loginwindow` 在启动后 2492.62 秒报一次准备超时，之后锁屏动画、唤醒和解锁通过。最小化时页面暂停，须在隐藏区间标记静置，恢复后立即切回活动状态。

**上版临时辅助箭头。** 仅在测试账户手动运行透明的 AppKit 窗口，使用 `NSCursor.arrowCursor` 的图像和热点，按 1.5 倍显示，跟随 `NSEvent.mouseLocation`，不接收点击。用户实测从终端到 Dock 再回来一直可见，位置正确。它不随系统改变形状，未加入启动包或登录项。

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

实机已确认单指移动和按下，误触、上报频率和滚动惯性仍待验证。
