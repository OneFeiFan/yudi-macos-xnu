# 独立模式手写笔输入回放

这是早期输入候选。当前驱动与实机结果见[焦点笔](REC-STYLUS.md)。

**PEN-3 是默认关闭的离线候选。** 已验证从模拟 evdev 到显示桥输出的输入记录。实际触控笔能否出点、方向是否正确、macOS 是否识别数位笔和压感仍待实测。现有硬件证据见[原装触控笔](REC-STYLUS.md)。

## 接入方式

[原生消费者](../tools/boot-native/native.c)完成 Anland 握手后，在现有 `poll` 中加入[手写笔读取](../tools/boot-native/pen-evdev.h)。与[键盘](REC-KEYBOARD.md)同时启用时共用输入目录监听，单开时使用自己的 inotify。没有笔设备不阻断桌面。缺少目录监听时，启动时已接入的设备仍可使用，后续新节点可能无法被发现。

- 按 `BUS_SPI` 和 `NVTCapacitivePenM80p`、`NVTCapacitivePenP81c` 精确选取节点。两种型号分别使用会话内稳定编号 1 和 2，与 `eventN` 的序号无关。只对这两个型号且同时具备 `BTN_TOOL_PEN` 和 `BTN_TOUCH` 的节点读取实时按键状态与六轴范围。未记录按键或笔迹。
- [转换器](../tools/boot-native/pen-input.h)使用当前 2880 × 1800 输出，暂按触摸屏的顺时针 270° 映射。每个型号独立组帧，仅让一个来源绘制。另一个来源同时上报时，等它离开后再接受新的笔画。
- 每个样本沿用现有 DATA 流。`TOOL`、`POSITION`、`TILT`、`FRAME` 各带自己的消息头，整组 112 字节一次发送。写入不完整就关闭连接，防止键盘、抬笔或触摸补进残帧。
- 丢帧后先取消旧笔画，忽略到下一个 `SYN_REPORT`。重新打开节点，丢弃旧队列和已读批次的尾部，重新读取 X、Y、压力、两轴倾角、距离和按键状态。仍按下时等到抬笔。取消后若同一节点已确认离开，发送一次无接触帧，通知[显示桥](../source/graphics/display-bridge/bridge-pen.h)恢复接收。
- 节点拔离或会话停止时，若仍能写入就取消可见笔画。已断开的连接无法保证对端收到取消消息。

## 离线验证

在 Linux 仓库根目录执行，需要 GCC、libdrm 开发头文件、Git，以及包含下列固定提交的本地 Anland 仓库。把 `ANLAND_REPO` 设为该仓库路径。[回放](../tests/test_fox_pen_native.c)使用临时 FIFO 模拟输入节点，拦截能力和状态查询。它使用真实 inotify、poll、套接字、固定版本的 Anland 解码器和显示桥收包代码，不读取物理输入设备。

```bash
set -eu
rev=c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d
mkdir -p out
d=$(mktemp -d "$PWD/out/pen-replay.XXXXXXXX")
export TMPDIR="$d"
git -C "$ANLAND_REPO" show "$rev:libdisplay_producer/anland_tablet.h" > "$d/anland_tablet.h"
echo "78f90046f878afc202cf31e5fe34490f4613f8fd922d9f64751bee439cb11bbf  $d/anland_tablet.h" | sha256sum -c -
for keyboard in 0 1; do
    nice -n 16 cc -std=gnu11 -Wall -Wextra -Werror -O1 -g \
        -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie \
        -Ivendor/anland/common -Isource/graphics/display-bridge -I/usr/include/libdrm -I"$d" \
        -DYUDI_REC_PEN=1 -DYUDI_REC_KEYBOARD="$keyboard" \
        tests/test_fox_pen_native.c vendor/anland/common/socket_utils.c \
        -Wl,--wrap=ioctl -Wl,--wrap=send -lm -o "$d/pen-replay"
    (cd "$d" && ./pen-replay)
done
rm "$d/anland_tablet.h" "$d/pen-replay"
rmdir "$d"
```

两轮都应输出 `PEN-3 native replay OK`，分别显示 `keyboard=0` 和 `keyboard=1`。本轮两项均通过 ASan、UBSan 检查，覆盖错误总线和名称、半帧不提交、双笔隔离、丢帧后按住重连、拔离和改号、同一数据流中的键盘事件、短写后结束会话。另行复核了只开键盘的拔插回放。

## ARM64 试验构建

需 AArch64 Linux 静态交叉工具链。下列命令只生成原生程序，输出路径须尚不存在。

```bash
mkdir -p out
YUDI_REC_PEN=1 bash tools/boot-native/build.sh out/pen-only
YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 bash tools/boot-native/build.sh out/pen-keyboard
```

本轮两种配置均通过 ARM64 静态链接及 ELF 检查。完整链路还要求[显示桥](../source/graphics/display-bridge/mac-anland-fixed-shared.c)和[访客 XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp)也按 `YUDI_REC_PEN=1` 编译并实际加载。回放未安装组件，也未启动蓝牙或验证实体笔的侧键、悬停、充电和应用绘制效果。

## 一次检查键盘、笔与现有触控

在主仓根目录指定包含 Anland `c1f3916f` 的本地仓库，安装 GCC、G++、libdrm 头文件及 ASan、UBSan。执行 `ANLAND_REPO=/path/to/anland.git bash tests/test_fox_pen_replay.sh --all-inputs`。同一入口覆盖键盘单开、手写笔单开、两者同时启用和访客 HID 报告。宿主构建工作流使用原有的 Anland 检出执行此项。普通发布产物默认关闭两个实验开关。

[橙狐组件包](../tools/boot-menu/recovery-kit.py)沿用两个环境变量生成输入程序。配套的 [显示桥](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/build-host-display.sh) 和 [访客构建](../source/xnulinux/scripts/vm-xnu-rebuild.sh)只读取 `YUDI_REC_PEN=1`，访客只把该宏传给 `XnuInput`。这三个步骤必须使用相同的笔配置。只做离线链接时使用[手写笔实验](REC-STYLUS.md)中的对象和原始发布件，避免修改现用套件。
