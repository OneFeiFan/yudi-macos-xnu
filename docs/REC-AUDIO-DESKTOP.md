# 桌面无线确认与音频共享页

AUDIO-17 是独立模式的离线配套实验。已将共享音频驱动追加到当前桌面 KC，并为同一套无线协议生成带可选音频的宿主模块。没有安装、开启音频或更改发布策略。

## 保留的能力

| 文件 | 桌面包 `0db119a0` | 联合候选 | 核对范围 |
| --- | --- | --- | --- |
| `firmware/kc.bin` | `398c887f` | `6451037f` | 原八个驱动的可执行段、注册、输入、无线及电源 ABI |
| `modules/xnu.ko` | `6b94aff8` | `2157247a` | 当前 Wi-Fi 断开操作、导入符号版本、设备依赖及默认关闭的 `rec_audio` |
| `bin/display-bridge` | `95eb5695` | [`ec4ad9d9`](REC-AUDIO-JOINT.md) | 保留电源和输入，增加 Anland 槽 4 |
| REC 播放端 | `574de2f9` | [`d9542049`](REC-AUDIO-JOINT.md) | 原唤醒输入及辅助快捷键、前台 USB 选卡 |
| macOS 输出插件 | 待配齐 | `0c961c62` | 与 `XnuShm` 匹配的 arm64e 对象，尚缺可加载驱动包 |

[访客构建](../tools/boot-menu/audio-work/desktop/build.py)先核对 [WIFI-15 与电源](REC-POWER-WAKE.md)、[桌面确认器](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-UI.md)、当前 KC 及其父版。两者原有 83 个 fileset 条目，均无 `XnuShm`。构建沿用桌面版无线五个对象和同一电源、笔、键盘对象，只在临时编译器的原有八驱动检查之后追加音频配方。没有替换无线流程、创建安装用回执或放宽旧包校验。

- 新 KC 有 84 个 fileset 条目、98 个预链接条目。原八驱动的可执行段逐字节一致。比较非 `__LINKEDIT` 段，仅 `XnuInput` 的 `__DATA+188` 和 `__DATA_CONST+11216` 两处链尾多了下一跳，原指针目标未变。
- 原工具 `verify-hosted-kc.py` 的 `driver_entries` 只列预置八项。额外读取 fileset 和预链接注册表，校验第九项的 341 个导入、6 项 KPI、655 个重定位点、kmod 启停目标和 C++ 初始化入口。原无线与 HID 共四处 SDK 槽 16 差异仍在，未增加差异，运行时兼容性待实机确认。
- [宿主构建](../tools/boot-menu/audio-work/desktop/companion.py)沿用 `rec-wlan.py` 的断开处理和单任务编译参数。保留 `rec_wifi`、`yw_departure` 以及此前 104 个符号版本。新增 `__cfi_slowpath`、`__get_free_pages`、`__wake_up`、`fixed_size_llseek`、`remap_pfn_range`，全部匹配工具包的导出记录。音频使用 Linux64 操作 833，无线仍用 832。早期 `0af936a5` 仅叠加过无线扫描，不能替代当前模块。
- 复用 [AUDIO-10](REC-CONFERENCING.md) 的音量版 `XnuAudio.o` 与 `Info.plist`，检查固定上游文件、补丁、对象架构、服务与用户客户端。原身份条件不变。与当前模块同时装载和播放未验证。

## 离线复现

[四项合成用例](../tests/test_fox_audio_desktop.py)无需 SDK 或私有文件，覆盖重复驱动、改变顺序、原驱动入口及注册变化、缺失 Wi-Fi 断开和 CRC 不符。

```sh
python3 -IB tests/test_fox_audio_desktop.py -v
```

完整链接沿用[桌面确认器的构建输入](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-UI.md#与电源及手写笔的联合配套)。`DESKTOP` 是含 `desktop.json` 和 `kc.bin` 的目录，`UI` 是含 `ui.json` 与确认器应用的目录。`AUDIO_SRC` 指向 [AFK-surf/xnulinux 固定提交](https://github.com/AFK-surf/xnulinux/tree/e1aacf6ce3018139ac3457b0e540056818fd3af1)，保留该提交的许可证、`kexts/XnuShm` 与 `tools/hosted/xnu-sound`。`SHM_OBJ` 按 [AUDIO-4](REC-CONFERENCING.md) 构建，当前对象摘要以 `8e0501aa` 开头。

`KERNEL_OUT` 为匹配的 FKI 外部模块构建目录，`RADIO_BUILD` 为生成 `rec-radio/modules` 的构建目录，含原模块、`build.*/xnulinux/xnu-ko` 和两份图形 `Module.symvers`。`JOINT` 指向 [AUDIO-16](REC-AUDIO-JOINT.md) 输出，`HAL` 含 `hal.json`、`Info.plist`、`XnuAudio.o`。使用配有 Capstone 5 和 pyelftools 的 Python 环境、既有 DVM 工具链及 LLVM 14、21。指定新的工作目录。

```sh
set -eu
umask 077
D=tools/boot-menu/audio-work/desktop
W=out/rec-audio-desktop/rebuilt
nice -n 15 python3 -B "$D/build.py" "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
    "$PEN" "$ROUTE_KC" "$POWER" "$DESKTOP" "$UI" \
    "$AUDIO_SRC/kexts/XnuShm/XnuShm.json" "$SHM_OBJ" "$W/pair"
nice -n 15 python3 -B "$D/companion.py" "$INSTALLER" "$KERNEL_OUT" "$RADIO_BUILD" \
    "$W/pair" "$JOINT" "$HAL" "$AUDIO_SRC" "$W/host"
```

本地 `out/rec-audio-desktop/` 保留 `selected.log`、`link.log`、`host.log`、`check.log` 及两份回执 `pair/audio-desktop.json`、`host/compatibility.json`。KC 含私有系统组件，仅在本机保存。公开复现只需源码、固定输入说明和校验方式。

## 进入实机前

1. 用 [macOS 音频工作流](REC-CONFERENCING.md) 链接并核验最终 CoreAudio 包。验证系统接受装载、发布 `XnuShm` 且播放器能取得映射。
2. 一次性配对新模块、九驱动 KC、联合桥、REC 播放端与[前台选卡入口](REC-AUDIO-MENU.md)。旧安装器会拒绝混用。继续让普通启动默认关闭，仅在用户明确选择时启用。核实已有设备管理器是否创建受限的 `/dev/xnu-shm` 及其生命周期。
3. 真机确认断网重连和授权、槽 4 首次播放、拔出静音、睡眠唤醒、输入和电源、退出撤回及关闭旧持有者。当前未安装候选，保留原有配套即可，无需回滚操作。
