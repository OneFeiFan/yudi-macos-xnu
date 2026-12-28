# 独立模式的 USB 耳机切换实验

**已用离线合成样本验证宿主播放路径。** 尚未接入橙狐菜单，没有实机听感、麦克风或摄像头验收。此版本保持默认关闭，不更改系统音量和内置扬声器路由。

## 解决的问题

[AUDIO-12](REC-CONFERENCING.md)要求在显示握手时指定一块可用声卡。之后只能自动重新选择原来的可靠标识。用户进桌面后才连接耳机，或者开会中改用另一块声卡，原先都要重新开会话。

这个实验允许前台明确选择新的 USB 输出、取消选择、断开后重新选择。继续用原播放线程、Anland 槽 4、SND1 共享环、ARM64 显示桥和 ALSA 播放路径。未选择时只等待控制事件、退出和挂断，不查询声卡、不发送 FORMAT、不取共享样本。未触及现有启动脚本。

## 设备归属与交接

只把卡号传给播放线程容易误播。USB 拔出后，同一编号可能立即分给其他设备。[选择端](../tools/boot-menu/audio-work/route.h)在展示选择项时持有只读的 ALSA 控制描述符，用户确认后用 SCM_RIGHTS 投递该描述符和卡号、设备号。没有序列号也能显式切换。同一选择只对应这次设备连接，不跨拔插沿用。

[播放线程](../tools/boot-menu/audio-work/route-worker.h)在打开 PCM 前后分别查询这个控制描述符。FKI 的 `sound/core/init.c` 中，`snd_card_disconnect` 将旧文件的操作替换为 `snd_shutdown_f_ops`，之后的 ioctl 由 `snd_disconnect_ioctl` 返回 `-ENODEV`。对应源码摘要见 `receipts.log`。打开时仍执行原代码的字符设备、USB-Audio、播放方向、卡号、设备号、48 kHz 双声道 S16 及准备状态检查。身份失效、设备忙或格式不符都保持关闭。采集路径不接受。

收到新选择时先停止旧 PCM，丢弃旧队列。若已经协商格式，复用原来的 `ARC_PARK` 和 `ARC_RESUME`，让发送线程从新写指针跟随。进程静音状态继续生效。用户取消或拔掉耳机后保持等待，不切回之前的设备。父端关闭会结束音频。屏幕和输入不在这个线程处理。

## 前台接入约定

1. 两端选用实验配套并显式设置 `YUDI_REC_ARC=1`。前台父进程用 `socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)` 建立单会话匿名通道。同 UID 的直接子进程启动前，只让子端描述符跨 exec 保留，将其十进制编号写入 `YUDI_REC_ROUTE_FD`。编号至少为 3。两端各关闭不用的副本。不要同时设置 `YUDI_REC_PLAYBACK` 或 `YUDI_REC_REPLUG`。继承检查在显示和输入设备打开前执行，不提供命名端口或常驻进程。
2. 前台调用 `aw_offer(path,&choice)` 准备用户可见的 USB 播放端点，路径形如 `/dev/snd/pcmC1D2p`。用户确认后调用 `aw_select(pair[0],&choice)`。发送成功、失败或取消时均关闭已取得的 `choice.control`。需要撤回时发送 `aw_select(pair[0],NULL)`。同一时刻仅允许一个未确认的选择，避免排队重放。选择未投递时旧设备尚未撤回，需要停止输出时应关闭父端。
3. 父端异步读取一个字节。`AW_ON` 只表示 PCM 已准备好。`AW_OFF` 表示撤回完成，`AW_REJECT` 表示选择无效，`AW_LOST` 是设备离线的主动通知。超时或通道中断时结束这次选择。若没有发布者处理已发出的格式消息，暂停确认可能在 2 秒超时后结束音频。驱动调用本身可能阻塞，不能据此宣称实时静音。
4. 不提供该描述符时，实验构建保留旧版单次播放或原设备重连方式。原始配套没有被替换，停止选用候选即可恢复。

## 复现和证据

Linux 主机需要 Python 3、GCC、GNU patch、ALSA UAPI 与 libdrm 头文件、ASan、UBSan。交叉链接另需 AArch64 GNU 静态工具链，输出用新目录。两条命令均不连接设备。

```sh
python3 -B tests/test_fox_audio_work.py -v
python3 -B tools/boot-menu/audio-work/build.py out/rec-audio-work/candidate
```

[构建器](../tools/boot-menu/audio-work/build.py)在一次性目录依次应用原 ARC 和[选择补丁](../tools/boot-menu/audio-work/route.patch)。沿用 `out/rec-audio-switch/paired/display-bridge`，SHA-256 前缀 `17437cd3`。该桥可按 [AUDIO-8 的构建步骤](REC-CONFERENCING.md)重建。当前仅重新交叉链接宿主静态程序，键盘与笔开启，辅助功能关闭。没有叠加另一个输入唤醒候选。

- `out/rec-audio-work/pair/route.json` 和 `receipts.log` 记录 38 项原始输入和 6 个 ARC 叠加文件与上轮一致。新增 4 项输入，3 个临时修改后的文件与回放相同。ARM64 成品 `pair/yudi-native-display` 摘要前缀 `8f7dae1b`。
- [回放](../tests/test_fox_audio_work.c)和 `out/rec-audio-work/test.log` 使用真实五槽握手、匿名套接字传描述符、原音频线程及混音共享区读取。用只读管道模拟控制句柄寿命，模拟 ALSA 调用、时钟跳变和共享区发布。验证父进程继承规则、默认关闭、延后选择、拒绝录音节点、多余描述符、打开前失效、打开中失效、C1 → C4 → 拔出 → C1 → 撤回 → C4、断开时静音与睡眠、同一槽恢复、选择端挂断。逐帧比对 256 帧双声道整数，结束时文件描述符数量回到起点。ASan、UBSan 和泄漏检测通过。
- 待完成前台菜单和启动器接线。仍要独立验证真实内核控制节点权限、USB 拔出返回、CoreAudio 和 XnuShm 发布、时延及实际出声。通话上行仍缺明确授权、可见录音状态和访客输入端点。本轮没有采集真实声音、启用麦克风或调整系统音量。
