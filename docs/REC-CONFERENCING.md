# 独立模式的会议音视频

2026-12-28 · 基于 `6a495b83` 与本地候选的离线验证。**尚无证据表明 macOS 能通过本方案使用扬声器、麦克风或摄像头。** 优先打通播放，先复用现有音频通道，不启动 Android 桌面或新增常驻服务。

## 现有路径与缺口

[启动器](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/device-launch/start.sh#L143)在 Android 下启动 Anland APK，在橙狐独立模式（REC）下连接原生显示程序。两种模式都有显示握手，右侧的硬件服务却不同。

| 能力 | Android 应用已有实现 | REC 可以复用和还缺的部分 |
| --- | --- | --- |
| 扬声器 | [AAudio 输出](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/consumers/anland_v5/android_consumer/app/src/main/jni/native_audio.c#L333)按实际打开的格式回报采样率和通道数 | [原生握手](../tools/boot-native/native.c#L73)已把第 5 个文件描述符（槽 4）留给双向 `SOCK_SEQPACKET`。已接可选 USB 播放端，默认关闭。内置扬声器路由及访客数据源仍缺 |
| 麦克风 | [主界面](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/consumers/anland_v5/android_consumer/app/src/main/java/com/anland/consumer/MainActivity.java#L2137)要求用户开启并授予录音权限 | [同一通道](../vendor/anland/common/protocol.h#L217)已有反向采集角色。还缺物理输入、独立授权、可见使用提示和访客录音设备 |
| 摄像头 | 同样须单独授权，使用 [Camera2 NDK](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/consumers/anland_v5/android_consumer/app/src/main/jni/camera_service.c) | [资源请求](../vendor/anland/common/protocol.h#L66)可传递描述符。REC 未提供相机服务、图像采集或访客摄像设备 |

[生产端库](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/libdisplay_producer/producer.cmake#L15)会编入 PipeWire 音视频实现。[B13 显示桥](../source/graphics/display-bridge/mac-anland-fixed-shared.c)未调用[音频描述符和相机请求接口](../source/graphics/display-bridge/anland_device.h#L249)。仅链接该库无法把 macOS 应用接进来。

**访客端还有一道独立缺口。** [上游 XnuAudio](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/XnuAudio.c#L1)是 48 kHz 双声道输出插件，依赖 `XnuShm` 共享环。本仓[八个打包驱动](../tools/prepare-kit.py#L16)没有 `XnuShm`。历史制盘流程曾禁用 `coreaudiod` 和 `audiomxd`。[现行新盘配置](../tools/gpu-native/launch/prepare-watchdog.sh)保留这两个音频服务，音频可用性需另行验证。

## 保留什么

[固定设备树的初始化脚本](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/recovery/root/init.recovery.qcom.rc#L7)加载 Q6、snd_event、GPR、SPF 和 ADSP loader 六个模块，链接 ADSP 固件并等待电池节点。**保留这条初始化路径。** [设备文件清单](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/proprietary-files.txt)与本地 `fox-image-1227/candidate` 的恢复根目录还含相机固件和硬件接口声明。未找到完整的扬声器、麦克风混音路由表或音视频服务启动项。不能据此断定厂商分区缺驱动，也不能认定设备已就绪。

## 采集板载扬声器的通路

接通板载扬声器需要知道原厂播放时用哪个 PCM、打开哪些混音开关、给功放加载什么固件。[采集脚本](../tools/boot-menu/audio-work/speaker-probe.sh)只读取这些信息，不加载模块，不打开声卡，不改混音。

```sh
adb push tools/boot-menu/audio-work/speaker-probe.sh /data/local/tmp/
# 安卓：先放着音乐，再以 root 运行
adb shell su -c 'sh /data/local/tmp/speaker-probe.sh'
# 橙狐：解锁后再运行一次
adb shell sh /data/local/tmp/speaker-probe.sh
```

输出目录含 `report.txt`、混音表和原厂配置副本。安卓那次须显示 `playing=` 大于 0。两次的差异就是独立模式缺少的部分。原厂配置属于小米，留在本机，勿提交。**首次出声前先确认功放保护固件已加载，并从最低音量开始。**

## AUDIO-1 单向播放传输

[接收器](../tools/boot-native/audio-playback.h)仅在播放端已确认双声道 S16LE、44.1 或 48 kHz 后使用。先发 `FORMAT / PLAYBACK`，再从同一套接字接收 `PCM`。单次调度最多读两包，每包至多 4,096 帧。`recvmsg` 直接写入尚未提交的环形队列。队列为 8,192 帧（32 KiB），空间不足一包就暂停读取，仍监听断开和错误。此上限只覆盖进程内队列，不含套接字积压或声卡延迟。

[离线用例](../tests/test_fox_audio.c)在单进程内调用真实 `accept_producer`，模拟发送端用 `SCM_RIGHTS` 收到五个描述符。只发送左右不同的计数样本，不接触音视频设备。可在仓库根运行下列命令。

```sh
d=out/rec-audio-session
mkdir -p "$d"
cc -std=gnu11 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined \
  -fno-sanitize-recover=all -no-pie -I/usr/include/libdrm -Ivendor/anland/common \
  tests/test_fox_audio.c vendor/anland/common/socket_utils.c -o "$d/audio"
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 "$d/audio"
```

本轮主用例核对 9,212 帧，拒绝 8 种异常包。格式发送受阻、发送端积压至 `EAGAIN`、取消或满队列断连后，现有触摸事件和双音量键停机请求均能处理。重新接入时旧样本已清除，重新协商 44.1 kHz 后又核对 32 帧。另已交叉编译 ARM64 测试目标文件。没有测量端到端延迟，也未验证真实声卡或 macOS 出声。


## AUDIO-2 接入 USB 播放端

[原生程序](../tools/boot-native/native.c)只在编译启用音频、启动时明确指定播放设备且生产端完成五槽握手后启动一个会话内的[播放线程](../tools/boot-native/audio-output.h)。无需新服务。现有启动脚本没有开启此功能。键盘与笔联合构建在关闭音频时与上批 `8223b2ea` 的可执行文件逐字节一致（SHA-256 `715592f2da21283020143076d5e94b002568285e0f96386074900aba97bdae2e`）。

**硬件范围。** 本地工具包 `modules/kernel.config`（SHA-256 `50c64d891479089b00910e70d837969274bbadacc62ccd16d6ab8c1078a6043e`）开启了 `SND_PCM`、`SND_USB_AUDIO`、`SND_SOC`、USB 双角色与主机支持。恢复根没有找到 `mixer_paths*` 或 `tinyplay`。这些证据不足以确认实机声卡枚举、USB 当前角色和板载扬声器路径。本候选仅使用明确选择的 USB 播放设备。

[ALSA 输出](../tools/boot-native/audio-alsa.h)直接使用 Linux PCM 接口，限制设备名为 `/dev/snd/pcmC<卡号>D<设备号>p`。检查 ALSA 字符设备、USB-Audio 驱动和播放方向。不扫描声卡，不写混音器，不打开采集端。先试 48 kHz，参数不兼容时再试 44.1 kHz。核对驱动返回的双声道 S16LE、实际采样率、每周期帧数和缓冲区，在确认 `PREPARED` 后才通过槽 4 发送播放格式。

- 设备忙时最多重试两次，间隔 250 ms。短写仅移除真实写入帧数，遇到 `EAGAIN` 时可取消等待，连续欠载且没有进展时停止音频。
- 断线时丢弃待播帧并留显示、按键和触控继续运行。同一套接字不重复发送格式，重新接入需新会话，暂不支持原地热插拔续播。
- 退出时通过 `eventfd` 通知播放线程并用 `DROP` 丢弃声卡队列。主线程最多等候 200 ms 后分离仍堵在系统调用里的线程。该线程不引用显示栈。此机制无法强制内核终止卡住的 USB 请求。

### 离线复现

在仓库根使用 Linux ALSA UAPI 头文件、GNU libc（含 `pthread_clockjoin_np`）及 AArch64 交叉工具链。以下命令只构建并运行[合成用例](../tests/test_fox_audio_output.c)，不访问设备。构建目录需为新目录。

```sh
d=out/rec-audio-output
mkdir -p "$d"
YUDI_REC_KEYBOARD=1 YUDI_REC_PEN=1 YUDI_REC_AUDIO=1 \
  bash tools/boot-native/build.sh "$d/final"
cc -std=gnu11 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined \
  -fno-sanitize-recover=all -no-pie -pthread \
  -I/usr/include/libdrm -Ivendor/anland/common \
  tests/test_fox_audio_output.c vendor/anland/common/socket_utils.c -o "$d/test"
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 "$d/test"
```

ARM64 静态可执行文件 SHA-256 为 `dd117fd2967954884ea3e913dac37deba65329e71dda00fec79aafbedb14f34f`。离线用例使用真实 `SOCK_SEQPACKET`、线程与取消事件，模拟 ALSA 设备调用。8 种非法路径和 9 种无效设备状态均未发出格式。短写、瞬时欠载、两档采样率、忙后恢复、满队列、拔出、生产端关闭及新会话通过。模拟 350 ms 写入延迟期间，触控与停机请求仍可处理，退出等待有界。证据在 `out/rec-audio-output/`。尚未测量物理播放、实际延迟或音质。

### 距离 macOS 出声还有哪些工作

1. 当前宿主库导出 `anland_device_audio_fd`，上批笔版显示桥 `48f3d3b2` 没有导入它，访客也缺已验证的输出设备。下一步接入实际访客输出及授权，复用槽 4 传输，核对访客音频服务状态、流格式、取消与重连。不要仅凭宿主可写判定成功。
2. 后续独立启动实验需要配套构建并明确把 `YUDI_REC_PLAYBACK` 只传给 [启动原生程序的命令](../tools/boot-menu/yudi-recovery.sh#L221)。值必须是实机核准的 USB 播放节点。未核准时保持未设置，实验结束去掉该设置并恢复默认构建。避免让设备试探任意卡号。
3. 不动 ADSP、电池、原盘或服务设置。后续访客改动仅用于专用工作副本，保留变更前配置和配套组件。播放通过后再评估麦克风和摄像头，默认不打开、不留存样本。

## AUDIO-3 从应用混音到播放槽

**已跑通两进程离线回放，未在 macOS 启动声音服务。** 测试让上游的 `doIO` 原函数写入真实 SND1 布局，宿主[读取器](../tools/boot-native/audio-source.h)通过现有 Anland 五槽协议把 PCM 发给 AUDIO-2。输入是合成左右声道计数，内存载体为测试用 `memfd`，只有输出设备调用由测试替身处理。未读取用户媒体。

预期接线如下。

1. 应用 → CoreAudio → [XnuAudio](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/XnuAudio.c)。插件的 `WriteMix` 把双声道浮点混音转成 48 kHz S16LE。当前回放调用这个写入函数，未运行完整插件或加载苹果框架。
2. [XnuShm](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/kexts/XnuShm/XnuShm.cpp) → `linux64_shm_publish` → [FKI](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/fki-ko/fki_shm.c) → `/dev/xnu-shm`。上游分配独立 64 KiB 连续区，限定访客映射身份，宿主按发布代次持有页面并在撤回时解除映射。当前八驱动组合没有这一段。不要挪用图形环或把旧会话的页交给新会话。
3. [SND1](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/xnu-sound.h) → B13 → 槽 4 → REC → ALSA。沿用[上游播放器](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/xnu-sound-play.c)的只读映射和重启丢弃规则。生产端直接发送 `AUDIO_MSG_PCM`，省去标准输出管道和 PipeWire 播放服务。当前固定 48 kHz，与只能接收 44.1 kHz 的输出不配对。

### 离线复现

常规源码测试无需下载上游。自选回放只需固定提交里的两个输入，脚本校验 SHA-256 后再构建。已有完整本地上游 Git 仓时可把下方 `"$src"` 换成该仓路径，省略下载。传入 `--host-kit` 会额外用 AArch64 交叉工具链和已备好的宿主库做链接检查。

```sh
rev=e1aacf6ce3018139ac3457b0e540056818fd3af1
src=out/rec-audio-source/upstream
dir=tools/hosted/xnu-sound
mkdir -p "$src/$dir"
for f in XnuAudio.c xnu-sound.h; do
  curl -fL "https://raw.githubusercontent.com/AFK-surf/xnulinux/$rev/$dir/$f" \
    -o "$src/$dir/$f"
done
python3 -B tests/test_fox_audio_source.py "$src" \
  --host-kit private/independent-1227/kit
```

[写入进程](../tests/test_fox_audio_writer.c)单独按 GPL-2.0-only 编译，核对上游 65,536 字节共享区、8,192 帧和 4,096 字节环偏移。[接收用例](../tests/test_fox_audio_source.c)覆盖真实五槽描述符交接、1,022 帧逐样本校验、跨环尾、重新开流、写端追过读端、短写、满套接字与断开恢复。拒绝采集方向、错频率、重复格式和错误映射大小。ASan、UBSan 和泄漏检查均通过。宿主包 `72d1602f` 的实际动态库可解析取音频槽和释放回调两个符号。[链接探针](../tests/test_fox_audio_bridge.c)不会安装到设备。证据在 `out/rec-audio-source/`。

上游 `XnuAudio.c`、`xnu-sound.h`、`xnu-sound-play.c` 和 `fki_shm.c` 标注 GPL-2.0-only，`XnuShm.cpp` 标注 APSL-2.0。该轮只把上游写入回调编入临时独立用例，不把这些源码或测试产物并入显示桥安装包。宿主按公开线格式读取，单次最多暂存一个周期（至多 4 KiB），复制后重新核对代次及写入进度。上游写端没有读端回执，极端并发覆盖仍需实机核实。

### AUDIO-3 遗留的接线和恢复

- 首先接上共享区发布和撤回。AUDIO-4 已在单独候选中采用宿主分配的方案。优先验证重复发布被拒、关机撤回、旧句柄 `POLLHUP` 以及映射不再读取新会话页。核对访客音频服务和插件实际装载后再接应用。
- 在 B13 初次连接和重连后重新获取 `anland_device_audio_fd`。映射仅在显式开启时使用。现有 `pre_release` 回调槽仅能有一个所有者，若已使用则合入同一回调。释放前让计时调度停止访问映射，再调用 `yas_release`。Anland 持有的原描述符由 Anland 关闭。
- 建议使用独立于屏幕翻转的同进程 2 ms 定时调度。现有显示等待为 8 或 24 ms，240 帧播放周期仅 5 ms，不能依靠显示循环每轮只送一个周期。暂未改变现有桥、驱动、KC 或启动器。恢复时继续使用封存配套，不启动实验接线。

## AUDIO-4 共享区的所有权与撤回

**仅供离线检查，默认流程未接入。** 当前设备内核的 FKI 没有导出上游的 `fki_foreign_page` 和 `fki_shm_publish`。直接套用原版 XnuShm 无法完成发布。实验补丁在已有的分段内存版 `xnu.ko` 内管理音频区，沿用 XnuDrm 对宿主物理内存的描述方式。未修改 Android 内核、原始 KC、桥或启动脚本。

- [宿主](../tools/boot-native/audio-owner/audio-host.h)默认 `rec_audio=0`。显式启用时，在可能导致初始化失败的步骤结束后、进入访客前，仅尝试分配一块对齐的 64 KiB 零页区。逐一排除与访客已分配段重叠的 16 个 4 KiB 页。由宿主独占，访客按 4 个 16 KiB 页使用，不进入 GPU 借页和普通分配。分配或注册失败只关闭音频。
- [双方查询](../tools/boot-native/audio-owner/audio-abi.h)沿用 Linux64，操作码 833，结构长 24 字节。只有空地址、空代次、正确标记和尺寸的请求能取回本次地址与代次。[访客补丁](../tools/boot-native/audio-owner/XnuShm.patch)保留 root 和 `_coreaudiod` 身份约束，使用和 XnuDrm 一致的物理地址范围和缓存方式。旧宿主不应答时停止启动该驱动。这里没有改动签名配置。
- [撤回规则](../tools/boot-native/audio-owner/audio-state.h)限定每个模块实例一次发布。宿主节点只允许有管理权限的 root 独占打开，映射限完整 64 KiB、零偏移、共享只读，禁止增加写或执行权限、随 fork 继承或写入转储。访问区已发布只代表传输可用，仍需等待合法的 SND1 和 协商成功的播放格式。
- 访客 CPU 退出并结束相关线程后，清零整块并标记代次无效。旧描述符收到 `POLLHUP`，不能再建立映射。旧映射看到零，页保留到模块正常卸载。现有 GKI 的 `drivers/char/misc.c` 通过 `fops_get` 持有模块，`mm/mmap.c` 给 VMA 持有文件引用，最终由 `fs/file_table.c` 的 `fops_put` 释放。强制卸载未开启。**泄漏的旧句柄或映射会阻止卸载**，读取端遇到挂断必须及时调用 `yas_release`，不强制回收或复用同一批页。

### 复现与边界

常规离线测试只用仓内文件、GNU patch 和支持 ASan、UBSan 的 C 编译器。它回放带与不带无线接口的两套补丁，直接运行双方请求代码和页归属检查。通过 `memfd` 检查撤回、迟到的旧代请求、仍持有旧映射时另一块内存写入新内容、重复撤回和禁止原地重发。内核文件引用和硬件映射本身仍需实机验证。

```sh
python3 -B tests/test_fox_audio_owner.py
```

有配套工具链时，可另外编译实际模块和访客对象。`kernel_out` 指已配置的 yudi ARM64 5.10 FKI 内核输出，`graphics` 是与之配套的 B13 构建目录，内有 `host/Module.symvers` 和 `scanout-provider/yudi-scanout/Module.symvers`。`sdk` 是包含 `scripts/build-native-kext.py` 与既有 K27 编译配方的目录，`kernel_macho` 为要核对的原内核。所有输入只读，结果写入 `out/rec-audio-owner/`。

```sh
rev=e1aacf6ce3018139ac3457b0e540056818fd3af1
src=out/rec-audio-source/upstream
mkdir -p "$src/kexts/XnuShm"
curl -fL "https://raw.githubusercontent.com/AFK-surf/xnulinux/$rev/kexts/XnuShm/XnuShm.cpp" \
  -o "$src/kexts/XnuShm/XnuShm.cpp"
python3 -B tests/test_fox_audio_owner.py --host "$kernel_out" "$graphics"
python3 -B tests/test_fox_audio_owner.py --guest "$sdk" "$src" --symbols "$kernel_macho"
```

本地候选 `xnu.ko` 摘要前缀 `0af936a5` 通过 ARM64 编译、MODPOST 和链接，`XnuShm.o` 摘要前缀 `8e0501aa` 为 arm64e 对象。原内核 `f9d26eb3` 中能找到它的 341 个导入符号名。这一步只核对对象和导入名。下一步单独验证联合链接。

## AUDIO-5 · 向现有扫描和输入 KC 追加 XnuShm

[离线链接工具](../tools/boot-native/audio-owner/link-kc.py)沿用[手写笔和无线诊断](REC-STYLUS.md#与无线诊断合用)的八驱动基线。它核对原始系统 KC、工具包清单和联合配套回执，复用笔对象，重编扫描所需的四个对象并逐一比对摘要。只在新目录追加第九个驱动，输出含原厂内容的私有实验 KC。没有安装入口、签名操作或默认启动变更。

无 SDK 的 CI 可以直接运行 `python3 -B tests/test_fox_audio_kc.py`。五个用例检查正常链表延长、各驱动代码被替换、旧指针被改写或遗漏、非指针数据变化、错误的驱动入口和初始化地址。

完整离线链接还需准备上一节的 `XnuShm.o`，以及手写笔与无线联合配套的 `KIT_KERNEL`、`STOCK_KC`、`DVM_TREE`、`NET_HEADERS`、`PEN_LINK` 和 `out/rec-scan/paired`。`AUDIO_SHA` 从上一步 `opt-in XnuShm.o` 行取得。使用[固定的上游描述文件](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/kexts/XnuShm/XnuShm.json)，原仓库附带 [APSL 2.0](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/LICENSE)。工具锁定该文件的 SHA-256，只在临时目录调整对象列表。

```sh
set -eu
umask 077
rev=e1aacf6ce3018139ac3457b0e540056818fd3af1
work=out/rec-audio-connect
recipe="$work/upstream/kexts/XnuShm/XnuShm.json"
mkdir -p "$(dirname "$recipe")"
test -f "$recipe" || curl -fL "https://raw.githubusercontent.com/AFK-surf/xnulinux/$rev/kexts/XnuShm/XnuShm.json" -o "$recipe"
python3 -B tools/boot-native/audio-owner/link-kc.py \
  "$KIT_KERNEL" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" out/rec-scan/paired \
  "$recipe" out/rec-audio-owner/XnuShm.o "$work/candidate" \
  --object-sha "$AUDIO_SHA" --pen "$PEN_LINK/XnuInput.o"
```

成功时标准输出为 JSON，需保留其中的 `kc` 摘要。输出目录已存在时拒绝重建。要对已有实验件只读复核，在命令后加 `--verify-only "$KC_SHA"`。链接结束但校验失败时可能保留 `kc.bin`，不得凭文件存在判定成功。不要上传 KC、工具包原件和本地输出目录。

### 本地联合结果

- `5a3f332a` → `136bf60b`。83 个原有文件集条目的顺序、位置和 97 条预链接记录全部保持，新增 `org.xnulinux.driver.XnuShm`。通过现有 `--fki-extents --fki-loans` 校验。
- 8 个原驱动的可执行段逐字节一致。单驱动比较排除集合共享的 `__LINKEDIT`。`XnuInput` 的 `__DATA+188` 和 `__DATA_CONST+8616` 仅指针链下一跳分别延长 584 和 8 字节，均指向新增驱动的有效修复位置，原调用目标和认证字段不变。其余代码和数据均一致。
- `XnuShm` 有 655 个指针修复位置，6 个 KPI 依赖的版本范围满足要求。已核对 kmod 名称、版本、头地址、启停入口、C++ 初始化器和 `IOResources / IOKit` 匹配声明。用户客户端仍限制 root 和 `_coreaudiod`。

**尚未在启动后的 IOKit 中验证实际匹配。** 只有配套宿主显式启用 `rec_audio=1` 并成功发布页面，驱动才会注册服务。仍缺 CoreAudio 插件接入、桥端送音时序和明确选择的播放端。真实映射、跨系统缓存可见性、旧 FD 挂断和正常卸载都待实机验证。此阶段继续使用原配套，无需替换当前系统的任何文件。

## AUDIO-6 · CoreAudio 输出回调和独立送音

**本地已经编出完整插件的 arm64e 对象，尚未生成可加载的驱动包。** 两进程测试运行[补丁](../tools/boot-native/audio-hal/XnuAudio.patch)修改后的实际回调与[宿主送音线程](../tools/boot-native/audio-clock.h)，没有启动苹果框架、操作设备、录音或读取用户媒体。

### 访客和宿主行为

- 访客清单保留上游的 `XnuAudio_Create` 工厂与唯一的 `XnuShmUserClient`。根据 SDK 的 `CoreAudio/AudioServerPlugIn.h`，增加 `AudioServerPlugIn_LoadingConditions`，只匹配 `XnuShm`。驱动仍要求原有身份检查。没有给插件增加其他用户客户端或网络访问。
- 第一个客户端 `StartIO` 拿不到 64 KiB 共享映射时返回 `kAudioHardwareNotReadyError`，不累计活动客户端数。正常时增加播放代次，发布 SND1。多个客户端共用一份映射。最后一个 `StopIO` 清除有效标志，解除映射并关闭连接。实时混音回调用非阻塞方式取得映射，不在回调里操作 IOKit。时钟按采样时间直接计算跨过的周期，重开后更新时间戳代次。
- 宿主在显示桥进程内使用一个可取消的线程，收到槽 4 的合法 48 kHz 格式后按协商周期的一半轮询，间隔限 1 至 5 ms，每次最多发送四个周期。没有屏幕刷新也能播放。挂断后先解除映射、关闭自己持有的描述符，再通知所有者线程已退出。Anland 持有的原槽仍由 Anland 关闭。
- [接线用例](../tests/test_fox_audio_bridge.c)已针对现有 ARM64 运行库完成链接核对。未来接入时，桥按会话保存零初始化的 `struct yas_clock`，只在显式启用后由同一个所有者串行处理连接和释放。连接成功后取得槽 4，撤回前调用 `yas_clock_stop`。若 `pre_release` 已有其他用途，必须复用原回调。默认显示桥仍未接入。

### 复现

[构建器](../tools/boot-native/audio-hal/build.py)检查上游三个输入的固定 SHA-256，再在临时目录应用补丁。上游 [XnuAudio.c](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/XnuAudio.c)、`xnu-sound.h` 和插件补丁使用 GPL-2.0-only。沿用同次提交的 [Info.plist](https://github.com/AFK-surf/xnulinux/blob/e1aacf6ce3018139ac3457b0e540056818fd3af1/tools/hosted/xnu-sound/Info.plist)，该文件没有独立 SPDX 标注。宿主时钟代码使用 GPL-3.0-or-later。两端按原有线格式独立编译和运行。

已有该版源码时，直接把 `src` 设为其 `tools/hosted/xnu-sound` 目录。以下命令只下载缺少的公开输入。Linux 回放需要 Python 3、patch、GCC、ASan、UBSan、ALSA 和 libdrm 头文件。交叉编译另外需要本机的 MacOSX26.1.sdk 与 LLVM 21。

```sh
set -eu
umask 077
rev=e1aacf6ce3018139ac3457b0e540056818fd3af1
src=out/rec-audio-source/upstream/tools/hosted/xnu-sound
mkdir -p "$src"
for f in XnuAudio.c xnu-sound.h Info.plist; do
  test -f "$src/$f" || curl -fL "https://raw.githubusercontent.com/AFK-surf/xnulinux/$rev/tools/hosted/xnu-sound/$f" -o "$src/$f"
done
python3 -B tests/test_fox_audio_hal.py "$src"
python3 -B tools/boot-native/audio-hal/build.py "$src" out/rec-audio-hal/object --sdk "$MACOS_SDK"
```

若 `Info.plist` 单独存放，两个命令均可追加 `--plist "$PLIST"`。在有 Xcode 的 macOS 环境，使用 `python3 -B tools/boot-native/audio-hal/build.py "$src" out/rec-audio-hal/xcode --xcode` 尝试直接链接。每次构建使用新的输出目录。工具只生成本地候选与 `hal.json`，不会安装、注册插件或修改签名配置。

### 证据与限制

- `out/rec-audio-hal/cross/hal.json` 记录对象摘要 `a28bc649`、工厂导出检查及依赖。Linux 的 `ld64.lld-21` 不能处理该 arm64e 对象中的认证指针重定位，极小空函数样本也只产生普通 arm64 包。工具拒绝使用该链接结果。macOS 的 Xcode 链接、正常加载条件、真实回调时限都未验证。
- `hal-replay.log` 对应两段各 1 秒、双声道 48 kHz 的计数样本。96,000 帧逐帧一致，环绕 11 次，没有跳帧或显示翻转。通过 4 种打开失败、双客户端、最后一次停止、时钟跨周期、重开和格式到达前取消。ASan、UBSan 未报告错误。
- `bridge.log` 记录用于 ABI 核对的候选链接结果。回放使用内存文件、真实 Unix 套接字和模拟 USB 调用。槽挂断来自实际关闭对端。共享页撤回通过管道读端产生 `POLLHUP`，核对旧映射和描述符释放，未执行真实内核卸载。
- 下一步需要在 Xcode 上链接检查，通过正常加载流程核对真实 `XnuShm` 和应用设备枚举，再评估明确指定的 USB 播放端。权限不足或组件不匹配时保持音频关闭。未更换配套文件，无需在设备恢复任何状态。

## AUDIO-7 · 手动构建 Xcode 检查包

[独立工作流](../.github/workflows/audio-hal.yml)进入仓库默认分支后，可在 GitHub 的 **Actions → Inspect experimental XnuAudio (arm64e) → Run workflow** 手动选择版本执行。它使用 `macos-26` 和 Xcode，只有仓库读取权限。没有推送触发器，不参与安装包、更新或发布，也不会启动插件。

本次只完成本地检查，**未触发 GitHub 构建**。工作流首次实际运行时，请看以下三项。

1. 构建器从固定的 `AFK-surf/xnulinux@e1aacf6ce3018139ac3457b0e540056818fd3af1` 读取三个声音输入，禁止拉取同名分支代替。Xcode 以最低 macOS 26.0 链接单一 `arm64e` 包，只导出 `_XnuAudio_Create`。
2. [独立校验器](../tools/boot-native/audio-hal/verify.py)重新比对源码、补丁、包标识、CoreAudio 工厂、服务匹配、用户客户端、动态依赖与导入导出。必须是 `MH_BUNDLE`，拒绝普通 arm64、通用包、对象文件和动态库。包只可依赖 libSystem、CoreFoundation、IOKit 和 CoreAudio。编译器省去未直接调用的 CoreAudio 库时可以通过。
3. 成功后在本次运行的 **Artifacts** 下载 `experimental-XnuAudio-arm64e`，保留 7 天。解压下载件后，在含清单的目录运行 `shasum -a 256 -c SHA256SUMS`。`inspection.json` 记录主仓提交、上游版本、Xcode、依赖、导出、实验宿主和访客代码摘要。`XnuAudio-arm64e.tar.gz` 含驱动、对应 GPL 源码、许可证、补丁、构建脚本和检查记录。归档会逐项回读并核对权限，排除 KC、磁盘和运行库。

### 本地检查与验证边界

`python3 -B tests/test_fox_audio_package.py -v` 只检查新增逻辑，不下载、编译或播放音频。六项测试覆盖手动入口、三个脚本步骤的语法、架构和类型拒绝、清单与驱动匹配、依赖和符号、归档范围与可执行位。另已用固定上游输入复核 AUDIO-6 的源码和清单摘要，以及 `XnuShm` 应用补丁后的服务和身份检查。现有 arm64e 对象不能当作驱动包。证据位于 `out/rec-audio-xcode/`。

检查报告反映构建时的源码配套，只能用于关联同版候选。它不证明平板已加载对应 KC 或 `xnu.ko`。实际 Xcode 链接和 Actions 归档仍待执行，macOS 是否接受加载、IOKit 是否提供共享页、应用是否能枚举设备和实际出声也均未验证。此流程没有修改签名、信任配置、默认音频设备或安装脚本。

## AUDIO-8 · 独立宿主播放实验件

**已在本地交叉链接两端的 ARM64 可执行文件。默认启动和安装包保持原样。** [构建器](../tools/boot-native/audio-host/build.py)只在临时目录对 B13 和 REC 源码应用[补丁](../tools/boot-native/audio-host/arc.patch)。运行时沿用显示桥、现有音频线程和 Anland 槽 4，没有新增服务、控制端口或图形拷贝。此处的 ABI 结果不能代替平板上的显示或播放验收。

### 连接与退出

- [桥](../tools/boot-native/audio-host/arc-bridge.h)在首次接入和每次重连完成后重新取得槽 4。等对端发来格式，才尝试打开 `/dev/xnu-shm`。共享区尚未发布时保留格式消息，最多每 100 ms 重试一次，不要求有新的屏幕帧。收到支持的播放格式后，原有音频线程独立送音。
- 实验两端都须显式设置 `YUDI_REC_ARC=1`。原生程序还须指定 `YUDI_REC_PLAYBACK`，只接受已获准的 `/dev/snd/pcmC数字D数字p` USB 播放节点，核对卡号、设备号、输出方向、声道、采样格式和实际协商结果。只支持 44.1 kHz、选择录音节点、输入非法或打开失败时不协商播放，不尝试其他声卡。这里不提供设备默认值。
- 只有实验原生程序在明确启用时才接受 `YUDI_REC_MUTE=1` 初始静音。省略或 `0` 表示正常播放。仅该实验进程内部使用 `SIGUSR1` 请求静音、`SIGUSR2` 请求取消静音，已有其他处理器时拒绝接管。不要向普通程序或未经确认的进程发信号。静音不改系统音量，维持选定的 PCM 会话并丢弃样本。请求由播放线程处理，播放期间轮询等待上限 20 ms，AUDIO-11 在持续空闲后延长到 100 ms。驱动阻塞时没有硬实时保证。
- [时钟检测](../tools/boot-native/audio-host/arc-sleep.h)对比 `BOOTTIME` 与前后两次 `MONOTONIC` 采样，区分调度延迟与休眠。唤醒后发送端重新跟随共享区写指针。[播放端](../tools/boot-native/audio-host/arc-sink.h)在恢复或静音切换时丢掉 ALSA 和本地队列中的旧内容，分批清空套接字积压。无法重新准备设备时关闭音频，不自动切换输出。
- 发布端挂断时结束音频套接字读写，使 REC 及时释放 PCM。原槽描述符仍由 Anland 管理。切换到回退连接前，`pre_release` 回调停止并回收本轮工作线程。显示桥可在新连接上重新取得音频。AUDIO-8 的原生程序沿用单连接生命周期。AUDIO-12 增加了可选的同一 USB 设备重连。

### 本地复现与结果

复用[笔输入桥](REC-INPUT-BRIDGE.md#离线构建)的本地 B13 工具包、固定 Anland 提交和 Vulkan 头文件，另需 GNU patch、Linux ALSA 接口头文件、libdrm 和支持 ASan、UBSan 的 C 编译器。首条命令无需私有输入。第二条使用未存在的输出目录，只写入本地实验结果。

```sh
python3 -B tests/test_fox_audio_arc.py -v
python3 -B tools/boot-native/audio-host/build.py \
  "$KIT" "$ANLAND_REPO" "$VULKAN_INCLUDE" out/rec-audio-host/pair
```

- `display-bridge` 摘要前缀 `cfbf3ab5`，`yudi-native-display` 前缀 `2a7baf1c`。前者使用原运行库，后者静态链接并保留键盘和手写笔。`arc.json` 记录源码、补丁后的文件摘要、库、工具链和 ELF 依赖。验证了原单拷贝路径要求的符号和 103 个强导入，动态依赖没有增加。没有改写原文件。
- `out/rec-audio-host/test.log` 记录定向回放。使用真实五槽握手、独立工作线程和套接字，模拟共享区、Anland 回调、USB 调用及系统休眠时间差。覆盖默认关闭、选择错误、共享区迟到、播放中静音、初始静音、恢复、断开重开与只支持 44.1 kHz 时拒绝。256 帧合成计数逐帧匹配。管道模拟共享区挂断，确认借用槽仍打开时播放设备已归还。
- 上述结果没有实际加载 ARM64 文件，未验证硬件休眠、XRUN 或 ALSA 错误后的恢复、真实驱动撤回、CoreAudio 实际加载或物理播放。实验件没有接入安装器。当前系统无需变更或恢复。

## AUDIO-9 · 从应用混音回调到模拟 USB 的联合回放

**已经接通两进程的离线播放路径，仍未在 macOS 中启动真实应用或听到实物出声。** 使用 AUDIO-6 的实装回调和 AUDIO-8 的宿主代码，在同一次回放中检验两个时钟、旧样本隔离和断链恢复。沿用固定上游 `e1aacf6c`，两端分开编译、分进程运行。没有采音、媒体文件、硬件访问或新常驻服务。

1. [访客用例](../tests/test_fox_audio_flow_writer.c)把模拟应用的左右声道计数送给真实 `StartIO / GetZeroTimeStamp / DoIO / StopIO` 函数体，每 5 ms 混音 240 帧。回调把浮点混音写入 SND1。替身提供 IOKit 连接与映射，Mach 时钟由单调时间换算为 24 MHz 计数。
2. [宿主用例](../tests/test_fox_audio_flow_reader.c)执行真实五槽握手，复用 Anland 槽 4、独立时钟线程、共享读取与 REC 播放代码。另一进程中的模拟 USB 按 48 kHz 独立消耗样本。逐帧检查双声道的数值和顺序。两端基于同一主机时间，未模拟真实晶振长期漂移。
3. 应用自己决定混音前的 100%、50% 或 0 增益。增益为 0 仍送出按时钟排列的零样本。REC 静音在设备输出前丢弃样本，不更改应用、USB 混音器或 Android 系统音量。AUDIO-9 当时尚未提供 macOS 输出音量控件，新增能力见 AUDIO-10。机身音量键仍归既有退出或选配辅助功能逻辑使用，实验音频不截获按键。

### 本轮修复

已知可写和实际写入之间仍可能发生设备休眠。[实验补丁](../tools/boot-native/audio-host/arc.patch)现在同时处理 `WRITEI_FRAMES` 调用返回的 `errno=ESTRPIPE` 和驱动在结果字段返回的 `-ESTRPIPE`。第一次挂起丢弃旧队列并重新准备 PCM，未成功写入任何新帧又发生同类错误时结束本次音频会话，防止反复重试。普通欠载 `EPIPE` 沿用已有恢复路径，重试仍未交付的样本。

### 复现与结果

使用 [AUDIO-6](#audio-6--coreaudio-输出回调和独立送音) 的 `src` 及 [AUDIO-8](#audio-8--独立宿主播放实验件) 的三个本地构建输入。若清单另存，首条命令追加 `--plist "$PLIST"`。回放只需源文件、Linux 测试工具链和头文件，第二条才需要 B13 工具包。

```sh
python3 -B tests/test_fox_audio_flow.py "$src"
python3 -B tools/boot-native/audio-host/build.py \
  "$KIT" "$ANLAND_REPO" "$VULKAN_INCLUDE" out/rec-audio-flow/pair --check-accessibility
```

- `out/rec-audio-flow/flow.log` 记录 148 次混音和时间戳查询。共写入 35,520 帧，模拟 USB 按顺序收到 30,240 帧。排除的 5,280 帧由明确静音的 2,880 帧、挂起的 720 帧及拔出和离线期间的 1,680 帧组成。没有旧帧混入重开会话。一次欠载和一次短写后进度恢复。双客户端、停止再开、休眠时间差、两种写入挂起返回方式、重复挂起停止及拔出后新会话通过。ASan 和 UBSan 没有报告错误。
- `receipts.log` 和 `pair/arc.json` 记录 35 个输入及 5 个临时叠加文件。全量回放和 ARM64 构建使用同样的叠加源码。桥仍为 `cfbf3ab5`，常规实验播放端为 `2431dcfa`。构建器明确关闭继承的辅助功能开关。仅附加 `--check-accessibility` 时才额外编出 `optional/yudi-native-display`，本轮其摘要前缀为 `6c8d1104`。没有更换普通输出。
- 仍需验证真实 CoreAudio 服务和 USB 音频时钟长时间漂移、物理重启与断链、休眠时驱动实际返回值及可听效果。联合回放无法证明这些行为，也没有改变已配对的系统或默认安装配置。

## AUDIO-10 · macOS 输出音量和静音

**已接通插件的 CoreAudio 控件和实际混音路径。** 仍为显式实验，系统声音设置与控制中心能否实际显示和操作控件，需要在真实 macOS 里确认。

原先插件的 `kAudioObjectPropertyControlList` 为空，应用静音和 REC 端丢帧都无法替代桌面音量控制。[插件补丁](../tools/boot-native/audio-hal/XnuAudio.patch)让 `Host Audio` 在设备控制列表和所属对象中公布音量与静音控件。两者分别声明 `kAudioVolumeControlClassID`、`kAudioMuteControlClassID`，作用于输出主声道。HAL 可按类枚举、查询和设置，变更后从原驱动接口收到 `PropertiesChanged` 通知。输入方向没有控件。

- 标量 0 到 1 对应线性增益，0 为无声，分贝换算范围为 −96 到 0 dB。插件初始为 100% 且未静音。应用先混音，`WriteMix` 每个块读取一次输出设置，直接在原有浮点转 S16 处应用增益。没有新增样本缓冲、传输或系统音量服务。
- macOS 静音仍走时钟并写零样本，静音中调音量不会自动出声。驱动存活期间停止再开始播放时保留设置。进程重启后没有单独持久化。REC 本地静音仍可独立丢弃样本。USB 混音器、Android 音量与机身按键归属均未改变。

### 离线复现

继续使用 AUDIO-6 的固定 `src`、许可及 SDK。若把 `Info.plist` 单独存放，两条命令均加 `--plist 文件路径`。构建输出目录须为新路径。

```sh
python3 -B tools/boot-native/audio-hal/build.py "$src" out/rec-audio-control/cross --sdk "$MACOS_SDK"
python3 -B tests/test_fox_audio_flow.py "$src"
```

- `out/rec-audio-control/cross/hal.json` 记录使用真实 MacOSX26.1.sdk 编出的 arm64e 对象 `0c961c62`。`receipts.log` 确认两项测试使用同一份补丁后源码 `ed61b235`，宿主 35 个输入及 5 个叠加文件与 AUDIO-9 一致。工厂导出、IOKit 依赖及原独立回调测试的编译通过。
- [属性测试](../tests/test_fox_audio_controls.h)直接调用补丁后的初始化、枚举、读取、写入和通知函数，Linux 侧以合成常量和宿主替身替代 CoreAudio。覆盖通道和类筛选、标量与分贝互转、静音期间改音量、拒绝错误尺寸和非有限值、重复设置不重复通知。首次测试脚本漏发停止前后的两条指令，断言拦住了缺项，修正后结果见 `replay.log`。
- 合成回放完成 6 次控件变更、168 次混音、40,320 帧写入。模拟 USB 逐帧核对 35,040 帧，按原场景排除 5,280 帧。停止再开仍为原先的约 −6.02 dB。欠载、挂起和拔出后仍按预期处理，ASan、UBSan 和泄漏检查没有报错。
- 未链接或安装新的驱动包。实机还需验证系统能发现 `Host Audio` 并可在声音设置中调整，暂停和重开时无异常声音，及长期播放时两个物理时钟的漂移。未在设备上操作，也未改变默认输出或已有配套。

## AUDIO-11 · USB 时钟漂移与空闲恢复

**实验播放端会根据声卡队列的小幅持续偏差调整样本数量。** 插件、共享区和槽 4 格式保持不变。仍需显式选择实验构建与 USB 播放设备。以下修改只存在于 [ARC 补丁](../tools/boot-native/audio-host/arc.patch)及其临时工作目录。

- USB 与访客各自按标称 48 kHz 工作。相差 220 ppm 时，理论上一小时相差 38,016 帧，足以多次耗尽四周期缓冲。此前 USB 只收到一帧就可开始播放。本版先积累两个周期，按实际硬件协商为 10 至 40 ms。短提示音在首个无数据的 20 ms 轮询结束时显式启动一次。此时设备若刚好挂起，按现有 `ESTRPIPE` 路径丢弃旧队列并重新准备。
- [播放端](../tools/boot-native/audio-host/arc-rate.h)每收到 4,800 帧读取一次 ALSA 状态，用硬件缓冲可写量及本地待写帧数估计积压。平滑后偏差在八分之一周期内时不再累加校正量。校正速率限制为 ±500 ppm，积满一帧时在未播放的队尾用同一权重插值两个声道，最多增减一帧。常规块覆盖 64 个间隔，32 至 65 帧的小块缩短插值区。更短的包等到下一份合适数据。没有新线程、样本队列或整段重采样。重复写入、短写重试不再计入新样本量。欠载、挂起及静音切换会清掉速率状态。
- `StopIO` 清空发布标记后，发送端确认空闲边界，将原 2 至 5 ms 的轮询延长至 20 ms。只有确认紧接着启动了下一代时才从已观察的边界发送首包。错过代次或发生唤醒时重新跟随写指针。播放线程连续十次空闲后将超时改为 100 ms。音频套接字、挂断和取消描述符仍可立即唤醒它。没有测量实际耗电，设备保持打开。

### 离线复现与边界

沿用 AUDIO-6 的 `src` 和 AUDIO-8 的本地配套。第二条命令在清单分开保存时加 `--plist "$PLIST"`。交叉构建目录必须为新路径。

```sh
python3 -B tests/test_fox_audio_arc.py -v
python3 -B tests/test_fox_audio_flow.py "$src"
python3 -B tools/boot-native/audio-host/build.py \
  "$KIT" "$ANLAND_REPO" "$VULKAN_INCLUDE" out/rec-audio-drift/paired
```

- [合成时钟测试](../tests/test_fox_audio_drift.c)实际执行队列反馈和插值代码，用整数帧推进两个时钟，模拟可写量并加入 ±12 帧抖动。`out/rec-audio-drift/short.log` 的七组场景各推进一小时虚拟时间。±220 ppm、240 或 960 帧周期下，末尾累计偏差为 83 至 334 帧。240 帧周期下另用 32 或 64 帧小块时为 78 或 58 帧。七组队列均未越界，同速场景未校正任何一帧。跨环尾立体声插值、空闲首包、跳代丢弃及短音启动均通过。未验证实际 USB 节拍、听感或电量。
- `flow.log` 沿用 AUDIO-10 的双进程回放，新增拔出重连后的短音启动与挂起竞争。40,320 帧中模拟 USB 接受 35,040 帧，按场景预期排除 5,280 帧。该替身只模拟提交、欠载、断开和挂起，不提供真实运行时队列深度。漂移测试另行覆盖了 32 和 64 帧小块。ASan、UBSan 及泄漏检测未报错。
- `paired/arc.json` 和 `inputs.log` 记录 36 个源码输入、6 个叠加文件和 ARM64 实验件。桥摘要前缀 `38e10252`，播放端 `b2ac849f`。已保留最终配套和初版回执，清理两个可重建的初版二进制。尚未安装或在设备上运行。

## AUDIO-12 · 在同一桌面会话重插原 USB 声卡

**默认保持拔出即关闭音频。** 仅在已选中 AUDIO-8 配套、明确指定了播放端点且确认这块设备有可靠的唯一序列号时，可在实验原生程序的环境中另设 `YUDI_REC_REPLUG=1`。初次选择仍由 `YUDI_REC_PLAYBACK` 指定。没有自动发现、设备选择界面或持久化标识。取消该变量并重开实验会话即可恢复原行为。

- [设备匹配](../tools/boot-native/audio-host/arc-usb.h)要求同一 USB 接口路径、厂商号、产品号、序列号与 PCM 播放设备号。原声卡从 `C1D2p` 变成 `C4D2p` 可以重连。拔出后若换了另一块声卡、端口或接口，保持静音。需要换卡时请在新会话中明确选择新的播放端点。无法读取身份、序列过短、包含不支持的字符或明显是占位值时，保留原来的一次播放路径。设备标识只在进程内比较，不写入日志或交接文件。
- 拔线后关闭旧 PCM。[原播放线程](../tools/boot-native/audio-host/arc.patch)通过已有槽 4 请求暂停，[发送线程](../tools/boot-native/audio-host/arc-replug.h)确认后停止拉取共享帧。确认之前到达的旧样本被丢弃。等待期间每 500 ms 至多检查一次原接口，原卡重现后在打开前后核对标识。新 PCM 必须仍满足 48 kHz 双声道 S16 播放要求。
- 配套两端在同一套接字确认恢复，不重复协商格式。发送端从当前写指针重新跟随。播放端清除旧队列、漂移校正和待恢复状态，沿用会话中的 REC 静音设置。macOS 音量和静音仍由原插件在混音端应用。暂停或恢复确认限定 2 秒。旧版不理解扩展时结束音频。取消、槽挂断和共享区撤回都能结束等待，不增加服务或影响输入。
- 这是防止误选常见设备的匹配条件。序列号不能证明设备身份。多块设备共用序列号、固件标识不可信、USB 拓扑不稳定或会议场合不能接受误播风险时，请保持关闭。真实橙狐中的 sysfs 链接、权限、USB 驱动对拔线的返回以及实际静音效果仍未测。仅处理能识别的断开，其他故障保持关闭音频。

### 离线复现

使用 AUDIO-8 的本地输入。仅运行新用例时无需设备、音频文件或私有工具包。

```sh
python3 -B tests/test_fox_audio_arc.py AudioBridge.test_switch -v
python3 -B tools/boot-native/audio-host/build.py \
  "$KIT" "$ANLAND_REPO" "$VULKAN_INCLUDE" out/rec-audio-switch/paired
```

[插拔用例](../tests/test_fox_audio_switch.c)运行配套的五槽握手、播放线程、共享区读取和套接字收发，替代 ALSA、sysfs、发布及休眠时钟。`out/rec-audio-switch/final.log` 记录默认关闭、无序列号、占位标识、同号异卡、异端口、打开前后身份变化、离线期间静音与休眠、原卡变号重连、暂停中关闭及发布撤回。断开时覆盖了整个共享环，恢复前后共检查 128 帧双声道计数，旧样本和错误输出均为零。未叠加的旧读端拒绝了额外请求。ASan、UBSan 和泄漏检测未报告错误。

`paired/arc.json` 与 `receipts.log` 记录 38 个源码输入、6 处叠加文件、ARM64 桥 `17437cd3` 及播放端 `8c2caa3c`。保留最终配套和初版回执，已清理重复的桥和中间播放端。没有安装、开麦或访问真实声卡。
