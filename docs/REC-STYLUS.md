# yudi 独立模式的原装触控笔

**实机进展。** `kit-a3f62a887e151f05`（KC `e735ebac`）冷启动后，焦点笔经[宿主蓝牙](REC-BLUETOOTH.md#焦点笔回连)自动连接。用户在 Safari 画板上用实笔画圈，位置正确。本轮画圈时未运行临时笔转鼠标程序。Safari 收到鼠标拖动，应用内压感、悬停预览、侧键和实际充电仍待验证。

此前在 `NVTCapacitivePenM80p` 采到 22 次接触及 22 次抬笔，桥接侧收到 1,836 帧连续实笔记录。原先只有数位笔事件时，画板没有响应。现由 [XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp) 保留 `XnuPen` 的压力及倾角，并为接触和抬笔补发绝对指针事件。[YudiPenPointer](../source/xnulinux/kexts/XnuInput/YudiPenEvent.h) 仲裁手指和笔的按下、释放，避免两路同时拖动。`yudi_pen_pointer=0` 可关闭补发。`yudi_pen_hid=1` 使用旧 HID 路径，不重复发送。

## 先区分三条硬件路径

[小米平板 6 Max 14 产品页](https://www.mi.com/xiaomi-pad-6-max)列出配套焦点触控笔的 8192 级压感、悬停预览和焦点键，并明确排除一代、二代灵感触控笔。这个结论只覆盖对应产品。不能把其他型号的私有指令、固件或侧键码直接套到 yudi。

| 路径 | 已有依据 | 仍须实测 |
| --- | --- | --- |
| 笔尖和位置 | [小米 yudi 设备树](https://github.com/MiCode/kernel_devicetree/blob/150762e24d861fd07d5489f7be0bc35d5c24d455/xiaomi/yudi-sm8475.dtsi#L148-L160)启用了 Novatek SPI 触控、笔支持和双精度选项。恢复环境也在 `spi@990000/novatek@0` 找到对应属性。 | 已实测 M80p 节点，独立断开蓝牙能否出点尚未验证。直接使用节点上报的轴范围。 |
| 蓝牙、按键和压感 | [焦点触控笔说明](https://www.mi.com/uk/product/xiaomi-focus-pen/)区分书写、截图、焦点键。[配对说明](https://www.mi.com/hk/support/faq/details/KA-636662/)涉及磁吸、蓝牙和充电。当前包由宿主 BlueZ 管理 QCA6490，已读取焦点笔电量。 | 分开观察位置、压力和按键。即使有坐标，也可能缺少来自蓝牙的压力或按键。不能假定三键都由 SPI 上报。 |
| 磁吸和充电 | 原厂 [yudi 充电驱动](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/202c7eaa479bdee197467e5e9c044a0d07234bf6/drivers/power/supply/qti_battery_charger.c#L1540-L1584)读取两路霍尔值，通过 `pen_charge_state_notifier` 通知状态变化。 | [只读属性](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/202c7eaa479bdee197467e5e9c044a0d07234bf6/drivers/power/supply/qti_battery_charger.c#L3498-L3593)位于 [qcom-battery 类](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/blob/202c7eaa479bdee197467e5e9c044a0d07234bf6/drivers/power/supply/qti_battery_charger.c#L8156)，以运行内核实有文件为准。磁吸状态、电量可读和实际充电是三项独立证据。 |

[本机恢复版本的模块清单](https://github.com/OneFeiFan/device_xiaomi_yudi/blob/ea948e195f842f20c39ee0cc8a1327058ae668b7/proprietary-files.txt#L12)固定了 `nt36532_touch.ko`，SHA-256 以 `e0c088d1ff75` 开头。该构建输入中能看到 `mipp_pen0`、`nvt_pen_press_get`、蓝牙连接状态、充电通知注册和两种笔名。实机有 `mipp_pen` 类。符号和类名不能证明特定数据包格式或实际连接状态。

## 实机枚举结果

下表来自独立模式冷启动的 `getevent -lp`。事件号仅是本次快照，运行时按名称和能力匹配。两个节点都报告 `BUS_SPI`，坐标范围 X 0–28799、Y 0–17999，倾角 X/Y 各 −60° 至 +60°，距离范围 0–1。

| 本次节点 | 名称 | 压力范围 | 判断 |
| --- | --- | --- | --- |
| `event9` | `NVTCapacitivePenM80p` | 0–8191 | 实笔接触、坐标和压力变化来自此节点 |
| `event10` | `NVTCapacitivePenP81c` | 0–16383 | 同一驱动同时注册，未证实 yudi 可用该型号 |

两个节点的键位是 `KEY_WAKEUP`、`BTN_DIGI` 和 `BTN_TOUCH`。Linux [代码定义](https://github.com/torvalds/linux/blob/v6.6/include/uapi/linux/input-event-codes.h#L401-L423)中 `BTN_DIGI` 和 `BTN_TOOL_PEN` 共用 0x140。没有枚举出 `BTN_STYLUS` 或 `BTN_STYLUS2`。按 [Linux 输入语义](https://docs.kernel.org/input/event-codes.html)区分工具在场、笔尖接触和离开。二值距离只能表达两个状态，不能据此推算悬空毫米数。

## 其他平板提供了什么证据

- [小米公开的 p81 驱动](https://github.com/MiCode/vendor_xiaomi_proprietary_touch-driver/blob/6957f6b646d1c919e175e6f9000eb50c8635273c/p81/nt36532/nt36xxx.c#L3746-L3798)把蓝牙与充电状态用于决定是否允许扫描，[同一文件的压力入口](https://github.com/MiCode/vendor_xiaomi_proprietary_touch-driver/blob/6957f6b646d1c919e175e6f9000eb50c8635273c/p81/nt36532/nt36xxx.c#L439-L467)处理带时间的压力数据。用于解释为何“有笔节点却不出点”可能发生。未核实其协议与 yudi 一致。
- [Pad 6S Pro 的 xiaomi-sheng-thp](https://github.com/ianchb/xiaomi-sheng-thp/tree/34046210932d654a4c0df0121ecc31c008f8148c)从原始触控帧计算位置和倾角并用蓝牙 HID 补充压感。[Piano 的实测记录](https://github.com/slwyts/Project-SunUEFI/blob/72466fa892d140f6a57b8f8c83f08e360cb1a4b8/docs/devel/hardware/pen-protocol.md#L133-L146)也分开处理屏幕定位和蓝牙数据。yudi 先验证原装驱动的标准 evdev 输出，避免再启动一个读取原始触控流的程序。
- [社区 Linux NT36532E 驱动](https://github.com/map220v/sm8550-mainline/blob/72c2e0906226507f9fe992ec3245c7f9cbd733bd/drivers/input/touchscreen/nt36532e/nt36xxx.c#L1096-L1143)展示从控制器报告生成标准轴和离开事件的做法。[ruan 社区实现](https://github.com/xstacy666/NebulaOS_ruan/blob/1eaa62486c9d420528ed0e663c1a6ec5739baac2/pen/xiaomi-pen-pressure.cpp#L6-L20)记录过缺失蓝牙压力时出现固定值。两者提醒验收时应检查轻重变化和离笔归零，不能只看设备名或最大量程。

## 最短接入路径

1. 在[现有原生消费者](../tools/boot-native/native.c)的轮询中分别识别手指和笔。笔使用 `ABS_X/Y`、`ABS_PRESSURE`、`ABS_TILT_X/Y`、`ABS_DISTANCE`，按 `SYN_REPORT` 组帧，避免把两种笔同时作为触摸重放。保留原始有符号倾角。先验证四角和倾斜方向，再决定是否沿用手指的 270° 映射。发生 `SYN_DROPPED`、断连或切换工具时取消旧笔画，恢复状态后再接收新帧。
2. [Anland 现有协议](../vendor/anland/common/protocol.h#L72-L90)已定义 20 字节的 `TABLET_TOOL/POSITION/TILT/FRAME` 四类事件。按当前设备量程归一化压感，坐标用整屏像素，倾角用度。沿用原 DATA 通道和[生产端的透传](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/libdisplay_producer/anland_device.c#L443-L464)，无需额外共享内存、进程或协议层。
3. [显示桥](../source/graphics/display-bridge/bridge-pen.h)的实验分支按工具组帧，完整的 FRAME 到达后才往同一份 `input_in` 写入一次。普通触摸仍由原逻辑处理。
4. [XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp)保留原有绝对定位鼠标、键盘与滚轮。现行版本由 `XnuPen` 直接派发，旧 HID Digitizers/Pen 设备仅作后备。确认 macOS 收到数位笔并在应用内画出随力度变化的线条后才可宣布压感可用。

## 排查未验证的笔功能

先在橙狐 shell 中只盘点能力和充电状态，不启停任何服务。磁吸、取下各读一次，可按实机环境使用以下命令。

```sh
for input in /sys/class/input/event*; do
    name=$(cat "$input/device/name")
    case "$name" in
        NVTCapacitivePen*) getevent -lp "/dev/input/${input##*/}" ;;
    esac
done
for key in pen_hall3 pen_hall4 pen_soc tx_iout tx_vout reverse_chg_state; do
    file=/sys/class/qcom-battery/$key
    if [ -r "$file" ]; then printf '%s=' "$key"; cat "$file"; fi
done
```

经用户同意后，仅针对上述两个笔节点限时采集同一段空白画布操作。依次悬停、轻压、重压、离开，再分别按三枚键并重新磁吸。只记录相对时间、在场和接触变化、压感和倾角范围、有效按键事件。不要保留笔迹、蓝牙地址或其他输入。若不出点，先比较同一支笔在已有配对的原厂环境与独立环境的连接、充电通知和笔事件，再决定是否需要蓝牙配套。此阶段不写 `mipp_pen0`、触控模式或反向充电开关。

## 早期离线实现记录

**PEN-1 只完成了 Linux 输入到 Anland 的转换。** [pen-input.h](../tools/boot-native/pen-input.h) 不访问设备，不分配后台线程，不写入系统设置。以下描述仅对应 PEN-1 当时的独立测试。测试用例的模拟按键不代表原装侧键能在该节点上报。

### 集成约定

1. 每个节点使用独立、初始为零的 `struct yudi_pen`。`yudi_pen_init(&pen, &config, &snapshot)` 只接受上表两种名称及 `BUS_SPI`。配置中的 `tool_id` 和 `device_id` 由接入方分配，非零，在同一会话内保持稳定。不要使用动态事件号判定笔型号，也不要把两个设备的半帧拼在一起。若两路同时报告同一支笔，先查清来源再选择一路。
2. `config.width/height` 是旋转后的总输出尺寸，`rotation` 取顺时针 0、90、180 或 270 度。`snapshot` 由六个 `EVIOCGABS` 的范围与当前值，以及 `EVIOCGKEY` 的工具在场、笔尖接触和按键状态组成。压力和距离按实测范围归一化，倾角作为有符号向量旋转。笔尖以 `BTN_TOUCH` 为准，悬停压力始终为零。
3. 声明 `struct InputEvent out[YUDI_PEN_RECORDS]`。逐条调用 `yudi_pen_feed(&pen, &event, out)`。返回 0 不发送，返回 4 时将四条记录分别封成现有 `DATA_MSG_INPUT_EVENT`，按 TOOL、POSITION、TILT、FRAME 顺序发送。不要在中途插入另一笔。帧时间取输入事件的毫秒时间，低 32 位。发送中断应按原会话断线处理，不能只补发后半帧。
4. `SYN_DROPPED` 会取消已发布的笔画，位置保持在上个完整样本。丢弃后续事件至下一次 `SYN_REPORT`，返回 `YUDI_PEN_RESYNC` 后重新读取快照并调用初始化函数。`YUDI_PEN_INVALID` 表示参数或状态错误。拔出、切换分辨率或更换工具前调用 `yudi_pen_disconnect(&pen, time_ms, out)`，将返回的取消事件发完再重新初始化。重连时已按下的笔须先离开或抬起才允许新笔画。

### 离线复现

从主仓根目录执行。第一条路径只用主仓头文件和 Linux 开发环境。

```sh
set -eu
out=out/rec-pen-1228
mkdir -p "$out"
cc -std=gnu11 -Wall -Wextra -Wconversion -Werror -Ivendor/anland/common \
    tests/test_fox_pen.c -lm -o "$out/replay"
"$out/replay"
aarch64-linux-gnu-gcc -std=gnu11 -Wall -Wextra -Wconversion -Werror -Ivendor/anland/common \
    -O2 -static tests/test_fox_pen.c -lm -o "$out/test-pen-aarch64"
```

若已有包含固定提交的 Anland Git 仓库，令 `ANLAND_REPO` 指向该仓库，再用[上游实际解码器](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/libdisplay_producer/anland_tablet.h)核对每组事件只有最后一条能提交。

```sh
set -eu
out=out/rec-pen-1228
mkdir -p "$out"
rev=c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d
inc=$(mktemp -d "$out/headers.XXXXXXXX")
trap 'rm -f "$inc/anland_tablet.h"; rmdir "$inc"' EXIT
git -C "$ANLAND_REPO" show "$rev:libdisplay_producer/anland_tablet.h" >"$inc/anland_tablet.h"
git -C "$ANLAND_REPO" show "$rev:libdisplay_producer/anland_device.h" | cmp - source/graphics/display-bridge/anland_device.h
git -C "$ANLAND_REPO" show "$rev:common/protocol.h" | cmp - vendor/anland/common/protocol.h
gcc -std=gnu11 -Wall -Wextra -Wconversion -Werror -O1 -g -fno-omit-frame-pointer \
    -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie -DYUDI_TEST_ANLAND \
    -Ivendor/anland/common -Isource/graphics/display-bridge -I"$inc" \
    tests/test_fox_pen.c -lm -o "$out/test-pen"
"$out/test-pen"
```

[合成重放](../tests/test_fox_pen.c)覆盖两种压力上限、悬停到接触、倾角、按键、离笔、两节点交错、丢帧取消、按住重连、旋转、尺寸变化及异常参数。主机重放及上游解码通过，ARM64 静态测试程序仅交叉编译。PEN-1 只涉及输入转换，尚无实笔落笔、蓝牙、充电、坐标方向和应用线宽的验收结果。

### PEN-2　从显示桥到独立 HID 笔

此实验默认关闭。显示桥和访客 `XnuInput` 同时加 `-DYUDI_REC_PEN=1` 才能送达完整笔样本。原生消费者也需要接通 PEN-1。普通触摸、鼠标与键盘仍沿用原路径。移除实验开关即可恢复默认实现。

- [显示桥组帧](../source/graphics/display-bridge/bridge-pen.h)使用固定版 [Anland 解码器](https://github.com/SuperTurtleDev/anland/blob/c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d/libdisplay_producer/anland_tablet.h)。同一工具按顺序提交四条记录，减去实际画面偏移并归一化坐标。黑边内不落笔。乱序、混入其他输入、数值非法、超过 100 毫秒仍不完整或断线都会取消当前笔画。取消时已按下的笔须由同一 `tool_id` 确认抬起。重连后完整快照已确认离开时，可发送一组该工具的 `flags=0` 记录。
- [共享记录定义](../source/xnulinux/kexts/XnuInput/YudiPenWire.h)沿用 [宿主现有的 8 字节读取粒度](../source/xnulinux/xnu-ko/xnu_main.c#L557-L565)。每次追加三条 `type=0x5950` 的记录，共 24 字节。`code` 高两位为片号，低 14 位是样本序号。三个值依次存储坐标、压力与倾角、标志和距离。未启用新功能的访客忽略该类型。
- [访客解码器](../source/xnulinux/kexts/XnuInput/YudiPenHID.h)等三个片段齐全才发布变化的 10 字节报告。设备名为 `xnulinux Pen`，页码和用途取自 [USB HID Usage Tables 第 16 节](https://usb.org/sites/default/files/hut1_5.pdf#page=170)。坐标上限 32767，压力上限 16383，倾角带符号。距离是归一化的 Z 值。放大 8192 级量程不会产生额外的硬件精度。
- 笔在场时，显示桥每秒重申一次当前状态。访客对相同状态去重。缺片、乱序或输入源消失时释放笔尖。若宿主进程消失且没有新输入，访客累计约 3 秒轮询休眠后也会释放。这是轮询时间，繁忙或暂停期间的实际延迟需测量。

在主仓根目录执行 [复现脚本](../tests/test_fox_pen_replay.sh)。仅设置 `ANLAND_REPO` 即可用 GCC、G++、ASan 和 UBSan 运行[显示桥回放](../tests/test_fox_pen_consumer.c)与[访客报告检查](../tests/test_fox_pen_hid.cpp)。若已有 K27 构建目录、MacOSX26.1.sdk、IONetworkingFamily-188 头文件和 AArch64 交叉编译器，可再指定另两项以构建两个对象。脚本不下载依赖，不连接设备。

```sh
export ANLAND_REPO=/path/to/anland.git
# 以下两项一起设置时额外编译显示桥和访客对象
export DVM_TREE=/path/to/prepared-dvm-tree
export NET_HEADERS=/path/to/IONetworkingFamily-188
bash tests/test_fox_pen_replay.sh
```

离线重放覆盖两种量程、悬停与接触、断开释放、黑边、压感、倾角、按键、丢片、跨工具混入、序号回绕、超时和普通触摸透传。首次对照中，未开启实验的显示桥 AArch64 对象和 XnuInput arm64e 对象均与 `6a495b8` 同条件编译产物逐字节相同。实验开启时两次构建的对应对象也一致。回放用管道模拟 `input_in` 的记录边界，未经过实机套接字、内核集合加载、IOKit 匹配和应用绘制。真实方向、写字时延、压感变化、掌托误触和侧键仍需实笔验收。

### PEN-2　可选的完整 KC 离线链接

已有上一步的 arm64e 对象及同批 `XnuInput.build.json` 时，使用 `--link-kc` 可跳过重放与编译。缺少清单的旧对象不得混装。仅需从源码编译此驱动时，在导出 `DVM_TREE` 和 `NET_HEADERS` 后运行 `bash tests/test_fox_pen_replay.sh --build-input`。需要同一次发布的完整安装包、其 `kernel.json` 指定的原始未压缩系统 KC、以及用这对输入生成的未修改访客 KC。不要把未改的访客基线与原始系统 KC 混用。

```sh
export KIT_KERNEL=/path/to/kit/kernel
export STOCK_KC=/path/to/kc-stock.unpack
export BASE_KC=/path/to/unchanged-hosted/kc.bin
run=out/rec-pen-1228/replay.XXXXXXXX  # 换成上一条编译命令输出的目录
obj="$run/kext/out/x12377/native-kexts/XnuInput/XnuInput.o"
expected=$(awk '$2 ~ /\/XnuInput\.o$/ && length($1)==64 {print $1}' "$run/objects.log")
bash tests/test_fox_pen_replay.sh --link-kc "$obj" "$expected"
```

脚本校验安装包清单、原始系统 KC、访客基线和笔驱动对象摘要，只在独立输出目录替换 `XnuInput` 的对象清单。保持原有 `keep` 和其余七个驱动不变。成功时 `out/rec-pen-1228/pen-kc.XXXXXXXX/` 包含 `link.log`、`verify.log`、`evidence.json` 和仅供本地核对的 `kc.bin`。不要将本机镜像或包含原厂组件的 KC 放入公开仓库。

首次离线链接通过，基线摘要前八位 `03ef041e`，新笔驱动对象 `fbce90cf`，输出 `9c29ffcb`。81 个文件集条目的身份和顺序保持一致。另七个驱动的独立代码与数据段逐字节一致，预链接注册信息一致。共用的 `__LINKEDIT` 段按整个 KC 组织，未计作单驱动内容。`XnuInput` 的可执行段发生变化，新增笔描述符，原有匹配规则保持不变。`verify-hosted-kc.py --fki-extents --fki-loans` 验证了 arm64e、八个驱动、原厂代码度量和内存接口。这次链接未加入无线实验，未安装、启动或验证 macOS 是否接受笔报告。

### 与无线诊断合用

分别做出上面的手写笔 KC 和[一次性无线诊断 KC](DUAL-BOOT-STUDY.md#从源码复现无线实验)后，可用以下命令确认两项改动能共存。`PEN_LINK` 指向上一步含 `evidence.json` 和 `XnuInput.o` 的目录。打包按本地副本、编译选项和五项访客输入核对，不依赖 `objects.json` 中的构建机路径。`KIT_KERNEL`、`STOCK_KC`、`DVM_TREE` 和 `NET_HEADERS` 沿用上文，输出目录需不存在。

```bash
python3 -B tools/boot-menu/wifi/build-scan-kc.py "$KIT_KERNEL" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
  out/rec-scan/paired --compare-pen "$PEN_LINK" out/rec-scan/guest
```

新一批联合 KC 为 `5a3f332a`，配套手写笔及键盘单独链接的 KC 为 `0711f916`，无线对照为 `05f00e09`。上批联合 KC 摘要前八位为 `a18db168`。相对于仅启用无线检测的 KC，83 个条目同序，含 `XnuEthernet` 在内的其他七个自有驱动各段内容不变，共用的 `__LINKEDIT` 除外。`XnuInput` 换成了含笔描述符的驱动。该结果只证明可以一起链接。输出标为 `REC pen + scan offline`，普通无线安装工具会拒绝它。当时的联合打包只通过离线演练。现行桌面使用[七驱动 KC](../tools/gpu-native/launch/README.md#离线复现)，上文的实笔结果对应新版 XnuInput。
