# USB 耳机在唤醒后恢复播放

AUDIO-19 只替换实验版 REC 播放端。须先在前台选择 USB 播放设备。睡眠后同一设备短时忙碌时尝试恢复，已拔出的设备、同编号的新耳机、扬声器均不会自动获得授权。未改 macOS 默认输出、输入设备或安装器。未部署。

## 失声的条件

[联合构建](../tools/boot-menu/audio-work/joint/build.py)投影后的 `ya_play` 首次遇到 `ESTRPIPE` 就重置 PCM。首次恢复到写入首帧之间，第二次 `ESTRPIPE` 会直接结束工作线程。原 [arc_gate](../tools/boot-native/audio-host/arc-sink.h) 的 `DROP` 或 `PREPARE` 一次暂时失败也会导致同样结果。[aw_run](../tools/boot-menu/audio-work/route-worker.h) 随即关闭控制通道，[前台选择](../tools/boot-menu/audio-work/menu/menu.hpp)结束。这两个条件均在原代码回放中复现。是否导致具体设备失声还需实测。

本地 5.10.272 的 `sound/core/pcm_native.c` 中 `snd_pcm_pre_prepare` 有 `-EBUSY` 分支。`sound/usb/pcm.c` 中 `snd_usb_pcm_prepare` 还会传递设备状态、格式和端点设置错误。测试中的错误由夹具注入。

## 改动和边界

- [投影补丁](../tools/boot-menu/audio-work/resume/wake.patch)沿用播放线程、同一文件描述符、原格式协商和清空积压的逻辑。重新写入前先检查取消、换卡和挂断。播放失败不会把旧声音补播到下一设备。
- [恢复逻辑](../tools/boot-menu/audio-work/resume/wake.h)对 `EAGAIN`、`EBUSY`、`EINTR` 和 `ESTRPIPE` 最多尝试七次。依次等待 0、8、16、32、64、128、256 毫秒，合计 504 毫秒。内核调用和调度耗时另计。等待期间不轮询持续报错的 PCM，只等取消、槽 4 断开、选择器事件或超时。
- PCM 报告 `PREPARED` 后仍需实际写入才能恢复预算。新的系统唤醒或静音操作单独计算。持续忙或拔出走既有停放和丢失通知。致命错误、上级退出或槽断开会终止播放。本轮没有自动打开新卡或恢复菜单外授权的路径。
- 只检查亲本文件并产出独立候选。原 [HAL 交付记录](REC-AUDIO-HAL.md)绑定 `d9542049`，不会替 `b1b35f44` 授权。恢复时保留原配套整组，勿单换安装文件。

| 对象 | 本轮离线核对 |
|---|---|
| 播放与输入进程 | AArch64 静态 ELF `b1b35f44`。键盘唤醒、笔、电源和无障碍源沿用联合投影，显示桥 `ec4ad9d9` 没有重编 |
| [九驱动桌面](REC-AUDIO-DESKTOP.md) | `6451037f` 含 XnuShm，原宿主模块 `2157247a`、会话脚本 `8dba9736` 和 arm64e 插件 `af863c9b` 保留 |
| [换网实验](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-SWITCH-GUEST.md) | 当前九驱动集合内 `station-probe.o` 为 `a2f67a53`。八驱动 `c977fef3` 内为 `79990883`，缺少 XnuShm。不能叠装这两份 KC。需以新网络对象重新链接九驱动集合，核对网络、输入、电源、音频映射与配套身份后才能联合验收 |

## 离线复现

只做故障回放需要 Linux、Python 3、GNU patch、GCC、ASan、UBSan、libdrm 开发头和主仓原输入。交叉编译另需 AArch64 GNU 工具链、静态 libc 和 AUDIO-16 至 18 同摘要的文件与回执。使用新输出目录。

```sh
python3 -IB tests/test_fox_audio_resume.py -v
python3 -IB tools/boot-menu/audio-work/resume/build.py \
  out/rec-audio-joint/pair out/rec-audio-desktop \
  out/rec-audio-hal-ready/delivery out/rec-audio-resume/rebuilt
```

[回放](../tests/test_fox_audio_resume.c) 使用实际 `ya_play` 和本机 Unix 包套接字，PCM 接口由内存夹具代替。三组通过。旧版两条退出路径均复现。新版连续暂停并短暂忙碌后，只有新发的 64 帧双声道计数样本写入。另覆盖持续忙、拔出、致命错误、取消、控制通道和槽断开、重新选择。第八次写入仍休眠时，前七次假就绪没有使重试无限延长。

证据在 `out/rec-audio-resume/` 的 `tests.log`、`repeated.log`、`arm64.log`、`pair/resume.json` 与 `local.sha256`。临时投影和回放可执行文件已自动清理。尚未验证 USB 硬件真实时序、CoreAudio 实际加载、功耗或唤醒时并发网络与输入，未改变设备和系统音量。
