# macOS 的声音

**2027-01-02，平板的共享内存就绪，系统设置没有音频输出设备。** `e5843ee3` 上安装脚本的本地签名检查通过，但音频服务拒绝加载 `XnuAudio.driver`。日志包含 `AppleMobileFileIntegrityError Code=-423` 和 `mapping process is a platform binary, but mapped file is not`。播放提示音返回 `AudioQueueStart failed (-66680)`。已移除本次未加载的插件。音量和静音按键有输入记录，播放进度和音量效果无法验证。早期实验见[会议音视频](REC-CONFERENCING.md)。

## 通路

```text
应用 → CoreAudio → XnuAudio 插件 → XnuShm 共享内存 → yudi-sound → 扬声器
                                   （宿主的 64 KiB）              （待接）
```

| 部分 | 位置 | 状态 |
| --- | --- | --- |
| 访客驱动 | [XnuShm](../source/xnulinux/kexts/XnuShm/XnuShm.cpp)，取自 [xnulinux e1aacf6](https://github.com/AFK-surf/xnulinux/tree/e1aacf6ce3018139ac3457b0e540056818fd3af1) 并应用 [XnuShm.patch](../tools/boot-native/audio-owner/XnuShm.patch) | 已是平板 KC 的第八个驱动。用正式配方链接的平板 KC 在虚拟机中启动并通过 |
| 宿主通道 | [audio-host.h](../tools/boot-native/audio-owner/audio-host.h)，`xnu.ko` 参数 `rec_audio=1` 时提供 `/dev/xnu-shm`，默认关闭 | 虚拟机通过。独占版由 [sound-host.patch](../source/xnulinux/fki-memory/sound-host.patch) 接入，实机 D12 确认共享内存就绪 |
| 宿主读取 | [yudi-sound](../tools/boot-menu/sound/yudi-sound.c) | 虚拟机通过 |
| CoreAudio 插件 | [hal](../tools/boot-menu/sound/hal/XnuAudio.c)，取自同一上游提交并应用 [XnuAudio.patch](../tools/boot-native/audio-hal/XnuAudio.patch)，带音量和静音 | 回调用例通过，实机加载被拒绝 |
| 扬声器 | [card.sh](../tools/boot-menu/sound/card.sh) 在橙狐加载声卡模块 | 实机识别八颗功放，声卡未注册 |

`yudi-sound` 默认降低 40 dB，不能高于原音量，每次开始播放用 200 毫秒渐入。`--quad` 输出扬声器后端需要的四声道 24 位格式。

## 构建与安装

`XnuShm` 在 DVM 源码树中编译，其 `objects.json` 作为 [native-kc.py](../tools/gpu-native/build/native-kc.py) 的最后一个参数。`PROJECT` 为本仓根目录：

```sh
python3 scripts/build-native-kext.py XnuShm "$PROJECT/source/xnulinux/kexts/XnuShm/XnuShm.cpp" \
    -I "$PROJECT/tools/boot-native/audio-owner" -I "$PROJECT/source/xnulinux/xnu-patches/include" --obj k27-obj
```

`display-modules.sh --exclusive` 自动把宿主部分编入 `xnu.ko`。装配器核对两边都有声音后才在启动参数中加入 `rec_audio=1`，只有一边时拒绝装配。

插件不进运行包，在 macOS 中安装一次：

```sh
python3 tools/boot-menu/sound/hal/build.py "$SDK" "$PREFIX" out/sound-hal
```

把 `out/sound-hal` 里的两个文件放进 macOS 的同一个文件夹，执行 `sudo sh install-sound.sh`。它核对摘要与签名，确认 `XnuShm` 存在，再放入 `/Library/Audio/Plug-Ins/HAL` 并重启 `coreaudiod`。加 `remove` 参数即可移除。没有 `XnuShm` 的旧包不会加载它。

## 扬声器

以下来自官方包 OS3.0.6.0.VMHCNXM 的 `vendor` 与 `vendor_dlkm`。平板使用的 OS3.0.306.4 需另行核对。

- 八个扬声器各用一颗 CS35L43，名称为 `BL`、`BR`、`TL`、`TR` 加低音 `L` 或高音 `H`。每颗有自己的 `*-cs35l43-dsp1-spk-prot.bin`，共用 `cs35l43-dsp1-spk-prot.wmfw`。
- `resourcemanager_waipio_mtp.xml` 中扬声器的后端为 `TDM-LPAIF-RX-TERTIARY-VIRT-0`，四声道、48 kHz、24 位。
- `mixer_paths_waipio_mtp.xml` 把 0 至 3 号槽依次给 `BL`、`BR`、`TL`、`TR`，高低音共用一槽。这些名称对应横屏的哪个方向尚未确认。
- 播放经 AudioReach，由 `libagm` 和校准数据建立通路。包内有 `agmplay`，可用于首次验证。

**首次出声前**确认八颗功放都已加载保护固件，`DSP1 Preload Switch` 已打开，`PCM Source` 为 `DSP`，从默认的 -40 dB 开始。原厂文件不进仓库。

## 在橙狐里准备声卡

2027-01-02，OS3.0.306.4 的橙狐独立启动。脚本装载 28 个模块，`adsp=running`、`mapper=yes`，返回 `YUDI_CARD_WAITING card=none pcm=0 amps=8`。设备树包含 `spf_core_platform/sound`，父设备已绑定驱动，`waipio-asoc-snd` 驱动目录中未见已绑定设备。加载约 80 秒后仍无声卡。未播放或操作混音器，重启后临时模块已清除。

橙狐只启动音频处理器（ADSP），没有加载声卡驱动，所以八颗功放未绑定驱动。

```sh
adb push tools/boot-menu/sound/card.sh /data/local/tmp/
adb shell sh /data/local/tmp/card.sh
```

解锁后、进 macOS 之前运行。它从平板自己的 `vendor_dlkm` 与 `vendor` 取驱动、功放固件和 `pd-mapper`，按 `modules.dep` 的顺序加载，等待声卡最多 20 秒。**不播放，不改任何音量或开关，不写分区，重启即还原。** 成功输出 `YUDI_CARD_READY card=… amps=8`，否则输出 `YUDI_CARD_WAITING` 或 `YUDI_CARD_FAIL`，报告在 `/tmp/yudi-card/report.txt`。

- 声卡要等设备树列出的所有编解码器都出现才注册，期间不报错。未接线的接口用 `stub_dlkm`，DisplayPort 用 `hdmi_dlkm`，缺少任一个都不会有声卡。蓝牙一项由橙狐启动时加载。
- `gpr`、`audio_prm` 与引脚控制通过 `pd-mapper` 得知音频处理器就绪。原厂恢复模式没有声音，不启动它。
- 已用官方 OS3.0.6.0 的真实模块核对：共加载 28 个，每个符号在使用前都已提供，不含 USB 和充电驱动。平板系统版本不同，以平板上的结果为准。

`YUDI_DLKM=模块目录 YUDI_RECOVERY_MODULES=modules.load.recovery python3 tests/test_rec_sound_card.py` 重复这项核对。

### 安卓出声时的功放状态

对比安卓空闲与播放时的混音器，每颗功放的设置只有下列变化，其余为保护固件的实时读数：

| 控制项 | 空闲 | 播放 |
| --- | --- | --- |
| `PCM Source` | Zero | DSP |
| `AMP Enable Switch` | Off | On |
| `ASPTX Ref` | None | Ref |
| `Noise Gate` | 51 | 16245 |

播放时 `AUDIO_STATE=2`、`CLOCK_OK=1`，保护处理器在工作。两种状态下 `DSP1 Firmware` 均为 `Protection`、`DSP1 Preload Switch` 均为 On。`DSP Set CAL_R` 是每个扬声器各自的校准值，橙狐中需先写入同样的值，保护才准确。平板的混音表、资源配置和 `wmfw` 与官方包逐字节相同。

## 实机采样

2027-01-01，Android 在播放测试音时报告内置扬声器路由，实听正常。复测期间播放位置从 11,520 帧增至 380,160 帧。`pcm32p` 的运行时名称为 `TDM-LPAIF-RX-TERTIARY-VIRT-2`，格式为 48 kHz、四声道、S24_LE。连续 24 个样本均为 `PREPARED`，停止后通道关闭。不要仅凭静态配置里的端口名选择实际设备。

[探针](../tools/boot-menu/audio-work/speaker-probe.sh)仅统计 `RUNNING`，本次输出 `playing=0 mixer=1`，T1 未达到手册条件。橙狐报告为 `playing=0 mixer=0`，8 颗功放未绑定驱动。macOS 的实体输出尚未接通。

## 验证

```sh
python3 -IB tests/test_rec_sound.py
sudo -E python3 tools/bench/bench.py run sound
```

另有 `tests/test_rec_sound_install.py` 检查安装脚本。第二条在真实的托管 XNU 中代替 CoreAudio 插件写入两段已知波形，共 96,000 帧，宿主逐帧核对顺序、数量和内容，并检查只允许一个读取者、停机后模块可以卸载。2027-01-01 通过，丢失 0 帧。
