# yudi 独立模式的原装键盘

**早期驱动核对。** 现行启动与实测结果见[键盘盖](REC-KEYBOARD-COVER.md#实测与限制)。当时橙狐能看到触点键盘对应的 I²C 设备，原厂驱动请求的 121 个符号版本均已对上。采样时驱动未绑定，也没有可用的蓝牙控制器。尚未验证实体键盘、触控板、快捷键或蓝牙输入。下文还提供可选键盘构建及离线回放。整个过程不加载驱动。

## 吸附和分离要分别处理

适用机型见[小米平板 6 Max 14 规格页](https://www.mi.com/xiaomi-pad-6-max/specs)。[锋潮科技对这套键盘的实测](https://www.anzhuo.cn/review/p_57729)记录了机身侧边触点、分离后的蓝牙连接、功能键行和触控板。

| 路径 | 本机的恢复环境 | 下一步 |
| --- | --- | --- |
| 吸附 | 设备树 `/proc/device-tree/soc/i2c@a94000/nanosic@4c/compatible` 为 `nanosic,803`。对应 `/sys/bus/i2c/devices/7-004c` 存在，采样时无 `driver` 链接。原厂 `nanosic_driver.ko` 同时声明匹配该设备树和 I²C 别名。 | 先验证接触、绑定、挂接和拔离时的输入节点。控制器存在不代表键盘已接上。原厂系统另有 `keyboardnanoapp@1.0` 服务和客户端，是否必需仍待验证。 |
| 分离 | 已有 `bluetooth`、`hidp`、`/dev/uhid`，但 `hci=0`。 | 先让恢复环境枚举控制器，再验证配对、HID 报告和重连。接回触点时必须避免两路重复上报。 |
| 笔 | 由 `nt36532_touch` 注册两种笔能力。 | 见[原装触控笔](REC-STYLUS.md)，笔和触控板应分别识别。 |

[SharkyWoA 的 NanosicKeyboard](https://github.com/SharkyWoA/NanosicKeyboard/blob/main/README.zh-CN.md)面向小米平板 6S Pro（`sheng`）的 Windows 驱动。可参考它将键盘、触控板和形态切换分开验证的做法。该机的握手、报告格式和触控板参数均未在 yudi 证实。

## 只读盘点

在 WSL 的仓库根目录准备 `adb.exe` 和变量 `serial`，平板进入 yudi 的 OrangeFox。默认脚本读取静态能力，不监听输入事件。仅向已知的两种 SPI 笔节点查询 `getevent -lp`，输出固定轴名和范围，去掉实时值。键盘仅按字母、回车和空格能力筛选，输出总线类型，不输出设备名、地址、位图或任何按键。橙狐的 Virtual Touch 会声明整套键码，因此排除 `BUS_VIRTUAL=0006`。带 `evdev=1` 的记录也可能是其他键盘。

```bash
adb.exe -s "$serial" exec-out "$(cat tools/boot-menu/read-accessories.sh)" </dev/null
python3 -B tests/test_fox_accessories.py -v
```

## 模块版本复现

还需 WSL 中的 `kmod`、`binutils-aarch64-linux-gnu`、Python 3，以及与在用内核同一次构建的 `Module.symvers`。将 `symvers` 指向该文件。以下命令在私有临时目录保存本机模块，比对完即清理。厂商二进制不纳入公开仓库。

[读取脚本](../tools/boot-menu/read-accessories.sh)的 `--keyboard-module` 分支只在独立挂载命名空间内只读挂载当前槽的 `vendor_dlkm`，校验模块名后将二进制写到标准输出。使用 `exec-out`，本次 `adb.exe shell -T` 传输时引入额外回车，会改变二进制。

```bash
python3 -B - "$serial" "$symvers" <<'PY'
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import subprocess as sp
import sys
import tempfile

serial, symvers = sys.argv[1:]
def fetch(command):
    return sp.check_output(["adb.exe", "-s", serial, "exec-out", command], stdin=sp.DEVNULL)

def entries(text):
    for line in text.splitlines():
        if line.strip():
            crc, name, *_ = line.split()
            yield name, int(crc, 16)

with tempfile.TemporaryDirectory() as directory:
    work = Path(directory)
    reader = Path("tools/boot-menu/read-accessories.sh").read_text()
    ko = work / "nanosic_driver.ko"
    data = fetch("set -- --keyboard-module\n" + reader)
    ko.write_bytes(data)
    print("module", len(data), sha256(data).hexdigest())
    wanted = dict(entries(sp.check_output(["modprobe", "--show-modversions", ko], text=True)))
    if not wanted:
        raise SystemExit("No versioned imports")
    available = defaultdict(set)
    def add(text):
        for key, crc in entries(text):
            available[key].add(crc)
    add(Path(symvers).read_text())
    def missing():
        return sorted(k for k, v in wanted.items() if available[k] != {v})
    print("kernel", len(wanted)-len(missing()), "/", len(wanted), missing())
    for name in ("qti_battery_charger_main", "panel_event_notifier"):
        dep = work / (name + ".ko")
        dep.write_bytes(fetch("cat /lib/modules/" + dep.name))
        note = work / (name + ".note")
        sp.run(["aarch64-linux-gnu-objcopy", "--dump-section",
                ".note.gnu.build-id=" + str(note), dep, work / "copy.ko"], check=True)
        active = fetch(f"cat /sys/module/{name}/notes/.note.gnu.build-id")
        if not active or note.read_bytes() != active:
            raise SystemExit("Loaded dependency differs: " + name)
        add(sp.check_output(["modprobe", "--show-exports", dep], text=True))
    print("with matched providers", len(wanted)-len(missing()), "/", len(wanted))
    if missing():
        raise SystemExit("Unresolved: " + ", ".join(missing()))
PY
```

本次 `nanosic_driver.ko` 为 440240 字节，SHA-256 为 `d87f6340ba21873e723ddabe7a8ef198c53d6eb8d4e61a735c13a34c3d3396db`。内核符号表匹配 118 项。两个依赖的 ELF build-id 均与已加载实例一致，它们提供余下 3 项。

| 提供模块 | 符号 | 版本 CRC |
| --- | --- | --- |
| `qti_battery_charger_main` | `current_battery_level_notifier_register_client` | `0x2eb25660` |
| `qti_battery_charger_main` | `current_battery_level_notifier_unregister_client` | `0x84156f29` |
| `panel_event_notifier` | `panel_event_notifier_register` | `0x9e521550` |

CRC 相同只能证明这些导入符号的版本匹配。加载策略、设备识别、供电、连接和实际输入仍需单独验证。

## 接入与验收

1. 复用[原生消费者](../tools/boot-native/native.c)已有轮询和 [Anland 输入通道](../vendor/anland/common/protocol.h)。默认构建保留原有触摸和双音量退出逻辑。试验版按来源区分机身按键与外设，键盘媒体键不能参与退出判断，安全组合不能传入访客。
2. [显示桥](../source/graphics/display-bridge/mac-anland-fixed-shared.c)已接受键盘消息。将 Linux `EV_KEY` 按下和释放分别转换成协议 `DOWN=0`、`UP=1`，不直接复制 Linux 的值。忽略重复值 2，由访客处理连发。[XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp)用 `linuxToHid` 处理小于 `0x100` 的普通键码，报告包含修饰键和 6 个普通键位。未映射功能键须单独核实。拔离、丢事件或切换通道时应释放本设备留下的按键和修饰键。
3. 触控板先区分相对移动和多点绝对触控。相对位移须累加到受屏幕范围限制的指针位置，再走现有绝对指针通道。分别验证左右键、拖动和滚动，不能把触控板当成屏幕触摸。多指手势、水平滚动和掌托抑制尚未验收。
4. 实机验收覆盖吸附、分离、重连、长按、组合键、拔离时按住修饰键、双音量安全退出和返回橙狐。只记录能力、通过状态和错误计数，不保存输入内容。

## 离线实现

**KBD-2 默认关闭。** 运行 `YUDI_REC_KEYBOARD=1 bash tools/boot-native/build.sh out/keyboard` 即可试编。输出目录应事先不存在。该选项只接收内核已注册的 evdev 事件，不加载 `nanosic_driver.ko`，不启动蓝牙、不读取私有报告。没有外接键盘仍可启动。实物触点键盘是否注册到支持的总线仍需确认。

- [热插拔](../tools/boot-native/keyboard-hotplug.h)在 DATA 握手成功后用 `yk_start` 监听 `/dev/input`，用 `yk_dispatch` 复用显示进程的 `poll`。仅在启动、目录变化或断开时扫描，不增加线程或定时器。若 inotify 不可用，仍扫描启动时已连接的键盘。
- 只选一条键盘通道，优先级依次是 I²C、USB、蓝牙。同优先级保持当前连接。接回时释放原按键并关闭旧通道，回落时重新打开仍在的设备。每次打开都有独立代号，避免复用旧事件。虚拟总线与直触屏不参与键盘选择。带多点或相对轴的复合节点只取普通按键，不生成指针事件。
- [键盘处理](../tools/boot-native/keyboard-input.h)按 `SYN_REPORT` 提交，与触摸串行写同一条 DATA 流。支持 `XnuInput` 有映射的 118 个键码，含 8 个修饰键，同时最多 6 个普通键。发生 `SYN_DROPPED`、一帧超过 32 次有效变化或拔离时，丢弃未提交内容，先释放普通键再释放修饰键。退出前尽量释放剩余按键。流短写或断开后无法保证访客收到抬键，必须重建连接。
- 试验版启动时必须找到机身双音量键。只接受 `gpio-keys`（总线 `0019`）的 `KEY_VOLUMEUP` 和 `pmic_resin`（总线 `0000`）的 `KEY_VOLUMEDOWN`，各自不能同时声明反向音量键。按键丢帧会清空组合状态。界面只发出 `YUDI_NATIVE_STOP_REQUEST`，退出仍由原有控制流程处理。

### 在 Linux 主机复现

在仓库根目录运行。需要 GCC、libdrm 头文件、AArch64 交叉工具链和静态 C 库。[按键回放](../tests/test_fox_keyboard.c)验证消息和错误处理。[接入回放](../tests/test_fox_keyboard_native.c)引入实际 `native.c`，以临时 FIFO 和合成设备能力替代硬件，使用真实 inotify、poll 和本地套接字，不访问实物输入设备。

```bash
set -eu
d="$PWD/out/rec-keyboard-1228/integrated"
mkdir -p "$d"
export TMPDIR="$d"
opts='-std=gnu11 -Wall -Wextra -Werror -Itools/boot-native -Ivendor/anland/common -Isource/graphics/display-bridge -I/usr/include/libdrm'
san='-O1 -g -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie'
nice -n 16 cc $opts $san tests/test_fox_keyboard.c -o "$d/unit"
"$d/unit"
nice -n 16 cc $opts $san -DYUDI_REC_KEYBOARD=1 tests/test_fox_keyboard_native.c \
    vendor/anland/common/socket_utils.c -Wl,--wrap=ioctl -Wl,--wrap=open -o "$d/native-replay"
(cd "$d" && ./native-replay)
```

编译两种实际静态程序，仅检查格式和摘要，不安装。

```bash
for variant in default keyboard; do
    flags=
    if [ "$variant" = keyboard ]; then flags=-DYUDI_REC_KEYBOARD=1; fi
    bin="$d/yudi-native-display-$variant"
    nice -n 16 aarch64-linux-gnu-gcc -std=gnu11 -O2 -Wall -Wextra -Werror -fstack-protector-strong \
        -static -Wl,-z,noexecstack -Ivendor/anland/common -I/usr/include/libdrm $flags \
        tools/boot-native/native.c vendor/anland/common/socket_utils.c -o "$bin"
    aarch64-linux-gnu-strip "$bin"
    aarch64-linux-gnu-readelf -h "$bin" | grep 'Machine:.*AArch64'
    if aarch64-linux-gnu-readelf -l "$bin" | grep -q INTERP; then exit 1; fi
    sha256sum "$bin"
done
```

本轮两项主机回放通过 ASan、UBSan 检查。覆盖双音量来源和缺失、触摸坐标、无键盘启动、蓝牙切换到触点、回落、重复事件、丢帧、拔离和流错误。回放中的一次 `YUDI_NATIVE_STOP_REQUEST` 是合成机身双键的预期结果。两种 ARM64 程序均通过编译、链接与静态 ELF 检查。尚未实机加载验证。触控板移动、多指手势、厂商功能键未实现。

### WAKE-1　休眠后的首个按键

普通锁屏静置时，按住的键应保持。宿主真正挂起时，键盘可能仍用原来的 evdev 文件描述符，松键却没有送达。模拟这种情况时，原实现把睡前按住的 Command 带到了唤醒后输入的 W，连睡前未提交的 Shift 也会进入下一帧。另一个回放将旧节点移出 `event*`，但保留文件链接。原实现继续从旧文件读事件，同优先级的新键盘无法接管。

启用 `YUDI_REC_KEYBOARD=1` 后，[原生消费者](../tools/boot-native/native.c)在 `poll` 返回时、触摸及键盘分发前调用 [`yk_resume`](../tools/boot-native/keyboard-hotplug.h)。沿用原有 250 毫秒空闲超时，不新增唤醒源。

1. 在键盘开始一批输入时取时钟基准。有按住的键或未提交的输入时，用前后两次 `CLOCK_MONOTONIC` 读数夹住一次 `CLOCK_BOOTTIME` 读数。新差值下界超过已知上界 1 毫秒以上才按挂起处理。这样可排除普通静置以及读取时线程被调度出去的影响。
2. 确认挂起后丢弃未提交的变化，先松开已转发的普通键，再松开修饰键。即使实体键跨休眠一直按住，也要重新按下才能继续使用。不会读取键盘的实时按键位图，也不会合成按下事件。
3. 目录发生变化时，将打开文件的设备号和 inode 与原路径核对。旧路径消失或指向别的节点，就释放旧来源并重新选择。已失效通道上的排队数据不会投递。

以下命令只跑故障回放。时钟和输入都是合成数据，不改主机时间，不触碰平板。

```bash
set -eu
d="$PWD/out/rec-wake-session"
mkdir -p "$d"
TMPDIR="$d" nice -n 16 cc -std=gnu11 -Wall -Wextra -Werror -O1 -g \
    -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie \
    -Itools/boot-native -Ivendor/anland/common -Isource/graphics/display-bridge \
    -I/usr/include/libdrm -DYUDI_REC_KEYBOARD=1 tests/test_fox_keyboard_native.c \
    vendor/anland/common/socket_utils.c -Wl,--wrap=ioctl -Wl,--wrap=open -o "$d/native-replay"
(cd "$d" && ./native-replay --wake)
```

| 合成条件 | 修复前 | 修复后 |
| --- | --- | --- |
| 运行中静置 120 秒，读时钟期间线程延迟 10 秒 | 保持按键 | 保持按键 |
| 同一节点挂起 10 秒，丢失松键，无 `SYN_DROPPED` | 首键受旧按键影响 | 先释放旧键，再转发首键 |
| 原节点改名且有排队事件，同时接入同级替代节点 | 继续使用旧节点 | 松开旧键，更换来源 |
| 唤醒后轮询无事件，随后到达迟到的重复和松键 | 未单测 | 释放一次，无重复输入 |

验收要求 `awake_idle`、`release_before_first_key`、`moved_source`、`idle_poll_release` 均为 1。本轮验证止于 Anland DATA 套接字。若时钟不可读、驱动静默丢键但宿主从未挂起、或下游在转交时断开，仍需分别验证。未实测合盖、实体按键或 macOS 恢复写作。

### WAKE-2　显示桥断连和访客松键

**构建时需要配套启用。** 原生消费者使用 `YUDI_REC_KEYBOARD=1`，显示桥和 `XnuInput` 沿用联合输入版本的 `YUDI_REC_PEN=1`。三端沿用原来的 Anland 消息和 `input_in` 八字节记录。普通构建未启用这些恢复逻辑。

[宿主读取端](../source/xnulinux/xnu-ko/xnu_main.c)每次只消费完整八字节记录。原桥把 `EV_KEY` 和 `SYN_REPORT` 分两次追加，写入不足八字节后仍继续追加，后续记录会错位。测试中一次三字节短写使预期 32 字节的两组记录只剩 27 字节。另一个故障是 `XnuInput` 在分配缓冲和 HID 接受报告之前就记下“已送达”，导致失败的抬键无法补送。

| 情况 | 联合输入版本的行为 |
| --- | --- |
| 正常输入或长按 | [显示桥](../source/graphics/display-bridge/bridge-keyboard.h)将一次变化和提交标记放入同一次写。空闲不发保活，不改变 `EV_KEY` 重复行为，也不会因静置松开修饰键。 |
| 连接丢失或桥重启 | 如有按住的键，断连时用 `EV_SYN/SYN_DROPPED` 清除旧状态。新进程启动也先清一次，覆盖旧进程未正常退出的情况。 |
| 追加短写 | 补齐未完成记录的无效尾部，再写复位标记。访客忽略损坏的提交。恢复前丢弃新输入，不排队重放文字。失败时用现有循环重试，避免同步等待重试。 |
| HID 分配或投递失败 | [访客键盘](../source/xnulinux/kexts/XnuInput/YudiKeyboardHID.h)只缓存成功的报告，清除在途按键并重试全松开状态。即使无人再按键，[原有输入线程](../source/xnulinux/kexts/XnuInput/XnuInput.cpp)也会继续重试。 |

在 Linux 主机运行[故障回放](../tests/test_fox_keyboard_release.cpp)。只使用匿名文件和模拟 HID 接收端，将真实的追加、修复和投递逻辑连在一起。该用例也已接入 `tests/test_fox_pen_replay.sh --all-inputs`。

```bash
set -eu
d="$PWD/out/rec-input-release"
mkdir -p "$d"
TMPDIR="$d" nice -n 16 g++ -std=c++14 -O1 -g -Wall -Wextra -Werror \
    -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie \
    tests/test_fox_keyboard_release.cpp -o "$d/release"
"$d/release"
```

通过条件为输出 `WAKE-2 OK`。本轮回放覆盖 48 种短写组合、断连、重启、写入失败、空闲长按和两类 HID 失败。比对 `6a495b8` 时，关闭扩展后的显示桥 ARM64 目标和 XnuInput arm64e 目标分别与同工具链原件逐字节相同。七份候选输入由[扩展清单](../manifests/rec-inputs.json)锁定，[输入核对](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/gpu-b13/verify-inputs.py)另行核对两个默认源码的原始摘要。

**边界**　修复按单个活动桥写入同一个 `input_in` 设计。故障期间的按键可能丢失，恢复后请松开再按。若桥进程被杀后一直没有重启，访客仅凭追加文件空读无法判定断线。若底层长期不可写或 HID 持续失败，也无法保证立即释放。未在实机验证包含这些改动的合盖、重连或恢复写作。

## 编辑和中英文切换

在 Linux 或 WSL 的主仓运行 `python3 -IB tests/test_fox_edit.py -v`。用例将合成按键送入 REC 键盘代码，经过本地套接字、显示桥的键盘分支和匿名记录，再用 XnuInput 的实际按键映射及报告函数检查 8 字节 HID 输出。覆盖左右 Control 加空格、Command 加 C、V、S、Z，Option 加方向键，Shift 加 Home、End，以及 Command 加 Shift 加 Z 和不同松键顺序。未访问物理输入设备。

这些组合在离线回放中均产生了预期的按下和释放报告。宿主不会自动将厂商专用语言键转换为 Control 加空格。切换到简体中文界面也不会自动添加拼音。请先按[语言说明](REC-LOCALE.md)添加需要的输入法，再确认系统设置中的输入法切换快捷键。实机验收时只在空白测试文稿中切换、输入、撤销并另存副本，检查休眠恢复及拔下键盘后首个按键是否正确。输入法、文稿内容和真实快捷键响应尚未在平板确认。

## 没有实体键盘时登录和输入中文

**需要带无障碍快捷键的橙狐实验版。** 普通版不会识别三连按。这个入口只负责触发 macOS 自带的快捷键。登录验证、键盘显示和选词都由 macOS 处理。实机登录窗口是否响应仍待验证。

1. 等 macOS 登录窗口或桌面出现。先点亮屏幕，松开键盘、触控笔和屏幕，连续短按三次机身**音量加**，每次都松开。不要同时按音量减，两个音量键一起按仍是退出请求。
2. 若出现[无障碍快捷键](https://support.apple.com/zh-cn/guide/mac-help/mchlp2975/27/mac/27)面板，选择“无障碍键盘”，完成后点输入框。系统如果只配置了一项快捷功能，会直接切换该功能。不能确定当前选项时请先用实体键盘进入系统调整。
3. 想在下次开机时看到键盘，在“系统设置 → 锁屏 → 无障碍选项”中启用“无障碍键盘”。这项设置影响[本机所有用户的登录窗口](https://support.apple.com/zh-cn/guide/mac-help/mchlaa57f797/27/mac/27)，可能需要管理员确认。只需临时使用时可以略过。桌面下的键盘在“系统设置 → 无障碍 → 键盘”中单独设置。
4. 要输入中文，在“系统设置 → 键盘 → 文本输入 → 编辑”里添加简体拼音，保留原来的输入法。用菜单栏[切换输入法](https://support.apple.com/zh-cn/guide/mac-help/mchlp1406/27/mac/27)，需要时选择[显示虚拟键盘](https://support.apple.com/zh-cn/guide/mac-help/mchlc74c1c9f/27/mac/27)。先在空白文稿里试一次中英文切换、选词、撤销和保存。

如果三次短按无反应，先看运行记录。`YUDI_REC_ACCESSIBILITY=1` 仅表示实体按键支持所需时钟。值为 0 时该入口关闭，没有此记录时先核对所装版本。两次手势至少间隔两秒。平板重启后，橙狐的解密和 macOS 登录是两个步骤。这个功能不处理橙狐的密码框，不会替用户输入、保存或记录密码。若只有登录窗口不响应，保留 USB 键盘等原有输入方式，按上面的系统设置检查登录窗口选项。

### 构建与回放

只在[联合装配](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md#生成配套镜像)的构建子进程中选择 `YUDI_REC_ACCESSIBILITY=1`、`YUDI_REC_KEYBOARD=1`、`YUDI_REC_PEN=1`。这三个参数不改变安卓日常启动。以下命令只生成显示程序并回放输入，不接设备。

```bash
YUDI_REC_ACCESSIBILITY=1 YUDI_REC_KEYBOARD=1 YUDI_REC_PEN=1 \
  bash tools/boot-native/build.sh out/rec-with-shortcut
python3 -IB tests/test_fox_edit.py -v
```

有原来[增量构建目录](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md#复用原始-ninja-对象增量构建)和相同版本 `HISTORY_LINK` 时，直接生成新镜像。程序重建整套不带手势的配套，与原链接清单逐项比对。只有此前的历史页、回退和其他配套输入全部相同时，才允许复用原橙狐主程序。没有上述输入时按联合装配说明从固定源码构建，在准备与生成覆盖文件的阶段都设置相同的三个开关。

```bash
YUDI_REC_ACCESSIBILITY=1 YUDI_REC_KEYBOARD=1 YUDI_REC_PEN=1 \
  bash tools/boot-menu/repack-panel.sh "$FOX16" "$ORIGINAL_BUILD" \
  "$B/image" --history "$HISTORY_LINK"
(cd "$B/image" && sha256sum -c --strict SHA256SUMS)
```

如果已有上轮联合装配保存的私有目录 `LOCAL`，新镜像需重新生成**匹配的启动包**。以下命令沿用同一工作盘和已核对的原安装目录 `STATE`，在含 `rec/tools/boot-menu/first-use.patch` 的新版安装包的 `prepare.py` 中重新检查各个输入。旧的 `--rec-local` 仍会选择原来的镜像。不要替换其内容或改写摘要。

```bash
python3 -IB "$KIT/prepare.py" --rec-state "$STATE" \
  --firmware "$LOCAL/firmware" --rec-guest "$LOCAL/guest" \
  --rec-inputs "$LOCAL/bridge" "$B/image" "$LOCAL/pen" "$LOCAL/scan" \
  --output "$B/prepared"
YUDI_REC_CHANGE=combined YUDI_REC_COMBINED="$B" YUDI_REC_PREVIOUS="$PREVIOUS" \
  YUDI_REC_PREVIOUS_IMAGE="$LOCAL/image" \
  python3 -IB tests/test_fox_input_pair.py Pair.test_local_update -v
```

`PREVIOUS` 指向旧的 `prepared/`。演练使用临时目录模拟选择、挂载与中断。`YUDI_REC_CHANGE=combined` 校验从普通版到带按键与提示的版本，准确差异为一个输入程序和三个 XML。两版输入程序相同、只增加提示时选择 `guide`。仅输入程序改变时用 `input`，这是原演练的默认值。实际回退前，先恢复与旧包匹配的橙狐，再恢复原选择。实机操作前请保留上一份完整镜像和启动包。

### 已验证到哪一步

- 在本轮主仓上，不启用快捷键时的键盘和笔程序与旧版逐字节一致。带快捷键的 AArch64 程序已进入离线镜像。第一步只替换了 `system/bin/yudi-native-display`。第二步在首帧前的启动确认页增加无键盘操作、USB 备用和双键请求关机提示，仅改动 11 项中的重启页与中英文资源。提示不会改变滑动确认和返回操作。启动包沿用同一访客 KC、显示桥和工作盘。
- 只接受经过设备能力核对的机身音量加节点。每次按住 35 至 350 毫秒，两次按下之间的松开间隔 45 至 450 毫秒。最后一次松开并收到同步事件后，通过原有数据通道一次发送 Option、Command、F5 的按下和反向松开。没有新服务、浮层或显示复制。输入丢失、按住物理按键、活动触控、过期、休眠或队列已满时放弃，不补发。
- 原生 C 回放在 ARM64 用户态模拟中通过。另一项回放经过显示桥与访客的真实按键转换代码，依次匹配六份键盘报告，最后无按键残留。尚未验证机身按键、电源管理、登录窗口、唤醒后输入或拼音候选窗。不在登录过程中采集屏幕或输入数据。
