# 独立模式的音频、电源与输入

AUDIO-16 将两份宿主桥合成一个 ARM64 程序，另将播放端与唤醒触控合成一个 REC 程序。已通过离线链接和合成回放。默认安装不变，尚未在平板播放。

## 配套关系

| 入口 | 原来的选择 | 本次候选 |
| --- | --- | --- |
| 运行库 `bin/display-bridge` | 音频 `17437cd3` 或电源 `95eb5695` | `ec4ad9d9` 同时接入槽 4 和电源消息，保留键盘、笔及原共享显示 |
| REC `/system/bin/yudi-native-display` | USB 选择 `8f7dae1b` 或带快捷键的唤醒输入 `574de2f9` | `d9542049` 共用同一轮询入口，保留触摸恢复、笔、键盘、辅助快捷键和可选 USB 播放 |
| 前台授权 | [AUDIO-15 菜单](REC-AUDIO-MENU.md) | 原有 `8dba9736` 会话脚本和 FD 7，未增加另一份脚本或常驻进程 |

两个旧桥占用同一路径。各启动一个还会竞争 Anland 生产端和输入写口。[联合构建](../tools/boot-menu/audio-work/joint/build.py)复用 [ARC 播放](REC-CONFERENCING.md)、[USB 选择](REC-AUDIO-WORK.md)、[输入恢复](REC-INPUT-RESUME.md)和原电源代码。它只读取 `power-wake/stage.py` 中三个字面替换，先在原始输入上核对投影 `37d5e4c9`，再叠加到 ARC 源码。若入口数或投影变化，重新审查。没有新增音频转发层。

原 `start.sh` 和 `bridge-runtime.sh` 与选用工具包逐字节一致。桥进程沿用同一套 6 个运行库和 4 个直接依赖。授权后，USB 输出准备完成才发送格式。槽 4 在音频时钟线程中传递 PCM，槽 2 的输入仍由原有事件循环处理。电源采样结果经原键盘写口发送，遇到未修复的半条输入记录会等待。关闭选择器只撤回音频。

## 离线复现

在主仓运行。回放需 Linux、Python 3.10 以上、GNU patch、GCC、ASan、UBSan、libdrm 和 ALSA 接口头。ARM64 链接另需 `aarch64-linux-gnu-gcc` 和 binutils。使用新的输出目录，保留现有配套。

```sh
M=tools/boot-menu/audio-work/joint
W=out/rec-audio-joint
python3 -IB tests/test_fox_audio_joint.py -v
python3 -IB "$M/build.py" "$KIT" "$ANLAND" "$VK_INCLUDE" "$W/rebuilt"
```

本次使用 `KIT=out/rec-shift-1228/installer`，其中宿主运行库归档摘要以 `72d1602f` 开头。`ANLAND=out/native-recipe-test/anland.git` 须有提交 `c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d` 对应头文件。`VK_INCLUDE=out/ports-20261212/deps/usr/include` 使用 `vulkan.h` 摘要前缀 `d2b65515`。构建仅输出两个 ELF 和 `joint.json`，不要求保留旧 ELF 或旧临时树。

若本机保留四组旧回执，可额外[核对与前版的关系](../tools/boot-menu/audio-work/joint/check.py)。本次 `$W/pair` 对应上面新建的 `$W/rebuilt`。

```sh
python3 -IB "$M/check.py" "$W/rebuilt" out/rec-audio-switch/paired \
  out/rec-audio-work/pair out/rec-shift-1228/power out/rec-audio-menu/menu
```

## 验收和剩余依赖

- `out/rec-audio-joint/pair/joint.json`、`build.log`、`receipts.log` 核对了 57 项输入、ARC 与电源源文件、菜单会话脚本及库。原来两份桥分别引入 104 和 100 个强符号，合并为去重后的 115 个，GLIBC 版本和提供方均匹配。原有禁用 CPU 整帧读取的链接检查通过。真实帧路径待设备验收。
- `check.log` 记录[联合用例](../tests/test_fox_audio_joint.c)。前台选中模拟 C1D2p，经实际会话脚本片段、父进程校验、SCM_RIGHTS 和原五槽握手，消费首个 `DATA_MSG_BUFS_READY` 后，用内存文件和模拟 USB 校验 64 帧立体声计数。播放期间和选择器关闭后各恢复一次触摸，检查抬起位置、快捷键取消、键盘断包恢复和四条电源记录。ASan、UBSan 和泄漏检查通过。没有执行真实预检、屏幕切换、传感器采样或物理播放。
- 当前电源与无线 KC `7314573f` 仍缺 `XnuShm`。早期音频 KC `136bf60b` 基于较早的输入和无线对象。下一步应在当前配套上单独追加该驱动，核对原八项，配齐支持 `rec_audio` 的宿主模块和受限 `/dev/xnu-shm`，再验证 CoreAudio HAL 的注册与发布。现有签名、启动策略和配套校验保持原样。
- 真实安装前还要将菜单、启动脚本和两个新 ELF 一起纳入新的受控装配与校验，检查真实 Android shell 的 FD 继承、RTC 唤醒、耳机拔出、音画和触摸。单换桥会被原配套校验拒绝。此次没有替换任何现役文件，无需恢复操作。
