# macOS → Anland 桥

[Anland](https://github.com/superturtlee/anland) 是为 Android 容器设计的 Wayland 显示通道：
消费者（Anland App）分配 dmabuf，生产者（KWin/Weston 后端）渲染进这些缓冲，内核/dmabuf
零拷贝，输入与剪贴板走守护进程协议。

本仓库的 `anland/mac-anland-bridge` 把 **macOS（xnulinux 访客）** 变成生产者：
它不是 Wayland 合成器，而是把访客的帧缓冲（`fb.raw`）拷入消费者缓冲，并把 Anland 的
输入事件翻译成 XnuInput 的 evdev 记录。

## 角色与数据流

```
Anland App（消费者）──dmabuf/fence──▶ display_daemon ◀──producer 会话── mac-anland-bridge
                                                                          │ fb.raw（1280×800）
                                                                          │ input-in（evdev 记录）
                                          XnuDisplay kext ◀───────────────┘
                                          XnuInput kext  ◀───────────────
```

- 帧：`anland_device_get_fb()` 取 dmabuf 并 `mmap`；每帧按整数倍缩放居中拷贝
  （`SWAP_RB=1` 修正红蓝），`anland_device_commit()` + `pageflip()`；
- 输入：`anland_device_poll_input()` → `EV_ABS`/`EV_REL`/`EV_KEY`/`SYN` 的 8 字节记录；
  软键盘文本（TEXT_INPUT）按 ASCII→键码表合成按键（含 Shift），剪贴板负载仅排空；
- 依赖：静态链接 Anland 的 `libdisplay_producer`（GPL-3.0），构建时
  `-DANLAND_DIR=<anland 源码树>`。

## 使用

```sh
# 1) 停掉 Linux 桌面会话（单生产者槽）
adb shell sh /data/local/tmp/kill_session.sh
# 2) 启动 macOS 桥（chroot 内，自动 bind /sys、display_daemon.sock、/mac）
adb shell sh /data/local/tmp/launch_bridge.sh
# 3) 在平板上打开 Anland App 即可看到 macOS
```

切回 Linux 桌面：停桥后运行 `anland/run_session.sh`（KWin/Plasma + Anland 后端）。

## 设计要点（踩过的坑）

1. **chroot 的 `/sys` 必须是真 sysfs**：空 tmpfs 会让 `drmGetDevice2()` 失败，
   Mesa 日志 `failed to retrieve device information`，最终 dmabuf 导入报 `EGL_BAD_PARAMETER`；
2. Android toybox 的 `mount` 不支持 bind（会当 loop 设备），用 KernelSU 的 busybox
   `mount -o bind`；
3. App 的 socket 预检查走 `su`；若本机 su 在 App 进程不可执行（EACCES），把
   `anland_settings.xml` 的 `use_root` 设为 false 直连 socket（0777，目录可穿越）；
4. GPU 用户态需要支持 kgsl 的 Mesa（本仓库验证组合：官方预编译 Mesa 27 +
   `MESA_LOADER_DRIVER_OVERRIDE=kgsl GALLIUM_DRIVER=kgsl FD_FORCE_KGSL=1`）。

## 限制与后续

- display_daemon 只有一个生产者槽：Linux 桌面与 macOS 二选一；并存需第二个 daemon
  实例 + App 的"第二个窗口"（Anland 已支持该 UI，本桥未接）；
- 帧率为 CPU 拷贝限制（2x 缩放 ~66 FPS）；把 App 输出分辨率设为 1280×800 可退化为 1x；
- 剪贴板内容、相机、音频尚未转发。
