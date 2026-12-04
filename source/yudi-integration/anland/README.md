# anland — macOS → Anland 显示桥（GPL-3.0）

把访客 macOS 的帧缓冲推进 [Anland](https://github.com/superturtlee/anland) 显示通道：
Anland App 充当消费者（分配 dmabuf），本桥充当生产者（填充帧、提交翻页），
并把 Anland 的触摸/键盘事件翻译成 XnuInput 的 evdev 记录。

## 组件

- `mac-anland-bridge.c` — 桥本体：静态链接 Anland 的 `libdisplay_producer`
- `CMakeLists.txt` — 构建（`-DANLAND_DIR=<anland 源码树>`）
- `enter-anland-ns` — chroot 启动器：bind 真 `/sys`、`display_daemon.sock`、`/mac`（`/data/local/tmp/xnu`）
- `run_session.sh` — 启动 KWin/Plasma（Anland 后端）会话，可选 `RUN_VKMARK=1`
- `kill_session.sh` — 清理旧会话
- `launch_bridge.sh` — 停掉旧桥并以 `SWAP_RB=1` 启动 macOS 桥

## 原理

1. `anland_device_open(sock)` 连接 display_daemon；等待消费者出现后
   `anland_device_get_fb()` 取到 dmabuf 集合并 `mmap`；
2. 每帧把 `/mac/fb.raw`（1280×800 BGRA）按整数倍缩放居中拷入当前 buffer
   （`anland_device_current_fb()`），`commit` + `pageflip`；
3. 轮询 `anland_device_poll_input()`：触摸→`EV_ABS`+`BTN_TOUCH`、指针→`EV_REL`、
   按键→`EV_KEY`、软键盘文本→ASCII 键码合成，统一以 8 字节 evdev 记录追加到
   `/mac/input-in`（XnuInput kext 消费）。

## 已知限制

- display_daemon 只有 **一个生产者槽**：Anland 里"Linux 桌面"与"macOS"二选一；
  并存需要第二个 daemon 实例 + App 的"第二个窗口"（未实现）。
- 帧率受 CPU 拷贝限制（2x 缩放实测约 66 FPS）；把 App 输出分辨率设为 1280×800
  可退化为 1x 拷贝。
- 剪贴板内容、相机、音频未转发；`fb.raw` 与消费者缓冲红蓝序相反，需 `SWAP_RB=1`。
