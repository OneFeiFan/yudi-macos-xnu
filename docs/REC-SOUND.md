# macOS 的声音

**通道已在虚拟机的真实 XNU 上走通，平板尚未出声。** 本页只写当前架构的通路。早期 AUDIO 系列的离线实验见[会议音视频](REC-CONFERENCING.md)。

## 通路

```text
应用 → CoreAudio → XnuAudio 插件 → XnuShm 共享内存 → yudi-sound → 扬声器
                                   （宿主的 64 KiB）              （待接）
```

| 部分 | 位置 | 状态 |
| --- | --- | --- |
| 访客驱动 | [XnuShm](../source/xnulinux/kexts/XnuShm/XnuShm.cpp)，取自 [xnulinux e1aacf6](https://github.com/AFK-surf/xnulinux/tree/e1aacf6ce3018139ac3457b0e540056818fd3af1) 并应用 [XnuShm.patch](../tools/boot-native/audio-owner/XnuShm.patch) | 虚拟机通过。尚未加入平板 KC 的驱动清单 |
| 宿主通道 | [audio-host.h](../tools/boot-native/audio-owner/audio-host.h)，`xnu.ko` 参数 `rec_audio=1` 时提供 `/dev/xnu-shm`，默认关闭 | 虚拟机通过。尚未加入独占版 `xnu.ko` 的构建 |
| 宿主读取 | [yudi-sound](../tools/boot-menu/sound/yudi-sound.c) | 虚拟机通过 |
| CoreAudio 插件 | [XnuAudio](REC-AUDIO-HAL.md) | 只做过离线链接 |
| 扬声器 | 见下节 | 未开始 |

`yudi-sound` 默认降低 40 dB，不能高于原音量，每次开始播放用 200 毫秒渐入。`--quad` 输出扬声器后端需要的四声道 24 位格式。

## 扬声器

以下来自官方包 OS3.0.6.0.VMHCNXM 的 `vendor` 与 `vendor_dlkm`。平板使用的 OS3.0.306.4 需另行核对。

- 八个扬声器各用一颗 CS35L43，名称为 `BL`、`BR`、`TL`、`TR` 加低音 `L` 或高音 `H`。每颗有自己的 `*-cs35l43-dsp1-spk-prot.bin`，共用 `cs35l43-dsp1-spk-prot.wmfw`。
- `resourcemanager_waipio_mtp.xml` 中扬声器的后端为 `TDM-LPAIF-RX-TERTIARY-VIRT-0`，四声道、48 kHz、24 位。
- `mixer_paths_waipio_mtp.xml` 把 0 至 3 号槽依次给 `BL`、`BR`、`TL`、`TR`，高低音共用一槽。这些名称对应横屏的哪个方向尚未确认。
- 播放经 AudioReach，由 `libagm` 和校准数据建立通路。包内有 `agmplay`，可用于首次验证。

**首次出声前**确认八颗功放都已加载保护固件，`DSP1 Preload Switch` 已打开，`PCM Source` 为 `DSP`，从默认的 -40 dB 开始。原厂文件不进仓库。

## 实机采样

2027-01-01，Android 在播放测试音时报告内置扬声器路由，实听正常。复测期间播放位置从 11,520 帧增至 380,160 帧。`pcm32p` 的运行时名称为 `TDM-LPAIF-RX-TERTIARY-VIRT-2`，格式为 48 kHz、四声道、S24_LE。连续 24 个样本均为 `PREPARED`，停止后通道关闭。不要仅凭静态配置里的端口名选择实际设备。

[探针](../tools/boot-menu/audio-work/speaker-probe.sh)仅统计 `RUNNING`，本次输出 `playing=0 mixer=1`，T1 未达到手册条件。橙狐报告为 `playing=0 mixer=0`，8 颗功放未绑定驱动。macOS 的实体输出尚未接通。

## 验证

```sh
python3 -IB tests/test_rec_sound.py
sudo -E python3 tools/bench/bench.py run sound
```

第二条在真实的托管 XNU 中代替 CoreAudio 插件写入两段已知波形，共 96,000 帧，宿主逐帧核对顺序、数量和内容，并检查只允许一个读取者、停机后模块可以卸载。2027-01-01 通过，丢失 0 帧。
