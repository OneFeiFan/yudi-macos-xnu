# 唤醒后同时使用键盘、笔和 USB 耳机

这是独立启动的可选显示程序，已完成离线配对和故障回放。默认启动、系统音量和真实设备均未改动。

## 两个旧程序会互相覆盖

[键盘版](REC-KEYBOARD-DAY.md)和 [USB 播放恢复版](REC-AUDIO-RESUME.md) 都生成 `yudi-native-display`。单独使用 `cc13d63a` 会关闭音频编译选项。单独使用 `b1b35f44` 会漏掉同一输入报告内的组合键修正。两个版本已共用键盘、触摸与笔的唤醒处理。

[联合构建](../tools/boot-menu/audio-work/workday/build.py)分别投影两个版本并核对来源，只把 `keyboard-input.h` 从 `89f11e50` 换为 `7240f9fe`。音频版的 `native.c`、显示和唤醒代码保持原样。保留键盘、笔、辅助功能及音频四个开关，沿用父进程的选择通道。没有前台明确选择的 USB 播放设备时，不探测卡、不发播放格式、不播放。无需新增进程。

## 构建和复验

从仓库根执行。需要 Python、GNU patch、AArch64 Linux GCC 和 binutils、libdrm 头文件。源码投影使用仓库保存的补丁和源文件，投影临时目录在结束时删除。

```sh
p=out/rec-workday-audio-1228
b=tools/boot-menu/audio-work/workday/build.py
nice -n 15 python3 -B "$b" "$p/build" --parents out
export WORKDAY_REF="$PWD/$p/build/yudi-native-display"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
nice -n 15 python3 -B tests/test_fox_workday_audio.py -v
```

目标目录必须尚未创建。已有本轮产物时请改用空目标。`--parents out` 会读取两份基线二进制和回执，还会核对 AUDIO-19 引用的桥、KC、宿主模块与 HAL 压缩包。单独从源码构建可省略该参数，仍核对源码投影锁，回执中的 `parents` 和 `reference` 为 `null`。无本地参考件的构建不能用于配套验收。测试需要宿主 GCC 和 ASan/UBSan。`QEMU_AARCH64` 可换为其他本地静态模拟器路径。省略两个环境变量时分别跳过对应测试。

| 比较项 | 实际离线结果 |
|---|---|
| GCC 11.4.0，静态 ARM64 | `83eeac88d2bb9acb29d554ddb59851484525e9eb4254524e44afe5b1cfe32784`，698536 字节。另一路径只用源码重编，结果逐字节一致 |
| 错配 | 暂存投影中分别换回原始键盘头、音频头、主程序源，均在交叉编译前被拒 |
| 同一进程的通道 | 原程序的五槽握手交付输入槽 2、音频槽 4。继承的独立选择通道拒绝输入事件。未选设备前键盘与笔可用，PCM 打开次数为 0 |
| 唤醒 | 模拟耳机 C1 的 PREPARE 阻塞，输入时钟跨 8 小时。按顺序抬起旧 Command+Tab，笔取消后须抬起再落笔，新的 Ctrl+Space 保留。两次 ESTRPIPE、两次 EAGAIN 后 C1 仅打开一次，只写入 64 帧新双声道样本 |
| 撤销和换卡 | PARK 与 OFF 完成后，冒充 C4 的 C1 控制句柄被拒。再次明确选择 C4，在等待 RESUME 确认期间组合键仍生效。C4 新增 64 帧，音频退出后输入仍可用 |

[回放](../tests/test_fox_workday_audio.py)在临时目录组合已有输入和 ALSA 夹具。[联合用例](../tests/test_fox_workday_audio.c)用同一套投影后的原生代码、实际 socketpair 和播放线程，宿主 ASan/UBSan 与 ARM64 QEMU 两端均通过。输入时钟、evdev、USB 设备、PCM、显示缓冲与桥端应答均为合成数据。夹具代发选择请求，未模拟用户真实点击，也未调用真实设备。8 小时是输入时钟跳变，音频通过注入暂停错误触发恢复。

## 交付边界

本地证据在 `out/rec-workday-audio-1228/`。`arm.log` 保留第一轮 ARM64 唤醒、错配和重编结果，`switch.log` 记录加入 C1 → C4 换卡后的双架构结果，`build/workday.json` 记录来源与配套信息。仅保留程序、回执、日志和摘要。

旧音频配套中的显示桥为 `ec4ad9d9`、启动者为 `8dba9736`、KC 为 `6451037f`、宿主模块为 `2157247a`、HAL 为 `af863c9b`。原 HAL 交付记录仍引用 `d9542049`。联合件回执保持 `installable=false` 和 `deployed=false`。不能覆盖旧包中的文件或直接混用另一组八驱动 KC。整组装配时还须重新核对选音菜单、主机、网络/输入驱动与音频 KC 的来源及兼容性。实机尚需检查耳机恢复、笔与组合键、换卡撤销、系统播放和回到橙狐，保留原整组回退件。
