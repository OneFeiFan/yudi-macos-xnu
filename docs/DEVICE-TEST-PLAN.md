# 批量测试手册

当前开发包为 `kit-e5843ee3c1ab051e`，工作盘沿用 TurnipMetal `c040d282`。最近完整渲染组合结果来自 `bd791bc2`，单项实测不能替代整轮渲染验收。

结果分四种：`PASS` 通过，`FAIL` 失败，`LOOK` 需要人确认，`NONE` 或 `SKIP` 没有测到。没有测到不能算通过。

## 十驱动实测

2027-01-02，26B123、`boot_a 95e949c6`、KC `af3e61c6`。电脑端 P1 至 P15 通过，P12 另用设备对应的厂商模块核对加载顺序。三次进入桌面后都正常关机，启动器均返回 0。最后单独启动橙狐测 T18，再重启清除临时模块。沿用本轮已覆盖的结论。

| 项目 | 实机结果 |
| --- | --- |
| T2、T6、T12、T15 | 冷启动正常。六次系统睡眠均超过一分钟，都能唤醒解锁。其中两次为实体双击，键盘和电源键各两次为输入节点模拟。另测短按电源熄屏和亮屏、黑屏时音量键不唤醒，均正常。睡眠通知有超时。无线回连单列 T16。 |
| T13、T14 | [声音插件](REC-SOUND.md)被系统拒载。音量与静音按键事件可转发，播放失败，不能确认音量变化或长按连调。 |
| T16、T17、T25 | [无线实测](REC-WIFI-NATIVE.md#十驱动无线实测)中五次唤醒均未自动回连。六次菜单切网仅两次联网。信号与速率可读，菜单刷新滞后。 |
| T22、T23 | [触控板](REC-TRACKPAD.md#手势交给-macos)实体缩放、滚动、轻点、按下与三指切换通过。USB 只确认程序就绪，实体 U 盘未测。 |
| T19、T20、T21 | [原生蓝牙](REC-BLUETOOTH.md#交给-macos-自己的蓝牙)的 D14 通过，但系统开关无法保持开启。停止配对和原生回连测试。切回橙狐后焦点笔自动连接，键盘盖走触点。 |
| T18 | [橙狐声卡](REC-SOUND.md#在橙狐里准备声卡)未注册，8 颗功放、0 个 PCM 设备。 |

## 2027-01-01 实机记录

- `1d100e9b` 进桌面后，蓝牙守护进程和无线进程分别退出，看护程序两次拉起成功。WPA2 关联仍返回 `-3903`，见[冷启动复测](REC-WIFI-NATIVE.md#wpa2-个人版关联失败)。Safari 多窗口负载约 46 秒时，显示进程取第 5772 帧失败并退出。正常关机并回退后，在宿主模块中增加一次复核和有界退回，连续不一致仍报错。
- `5ef7dfb1` 通过 T3，原生 `en2` 完成 WPA2 关联、取址与 HTTPS 访问。详见[连接实测](REC-WIFI-NATIVE.md#wpa2-个人版实机修复)。
- `bd791bc2` 只替换宿主 `xnu.ko` 及配套摘要。Safari 240 秒、10 轮窗口操作、两段 22 秒 4K Main10、锁屏静置、解锁后 90 秒 Safari 与视频重叠均已完成。未再发生显示退出，也未再次触发帧校验不一致。坏帧处理分支由离线回放覆盖。
- 测试窗口关完后，在等待输入的静态页面上提前标记了 `interaction active`，触发一次停帧记录。现场像素与帧号相符，下一次点击后帧号继续递增。同一启动补采进入设置、切换电池与通用，均正常。下次将等待输入标为 `idle`，发出实际操作时再切到 `active`。锁屏静置在该轮只测了面板熄屏和唤醒，未覆盖 T6 的系统睡眠。

## 补测结果

以下是 2027-01-01 的记录。实机 T2、T3、T5、T9、T11 通过，T1、T6 未通过，T4、T7、T8 仍有分项待核对，T10 未测。通过的项目各自沿用对应版本。后续[停帧修复候选](../tools/boot-menu/panel/README.md#壁纸动画停帧)只通过电脑端回放与装配，不能沿用上一包的渲染验收。

| 项目 | 实测结果 |
| --- | --- |
| T1 | Android 内置扬声器可听见测试音，[播放期间的采样](REC-SOUND.md#实机采样)未满足脚本条件。 |
| T2、T5 | 触屏切页正常，插拔电源时菜单栏图标和底层状态均变化。重新接线有两条 USB 告警，ADB 自动恢复。 |
| T4 | 开放和 WPA2 热点均能上网，[直接切换](REC-WIFI-NATIVE.md#切网与唤醒复测)出现失败。错误密码与 WPA3 尚未实测。 |
| T6、T7 | 键盘盖和电源键唤醒成功。两次[单点触屏未唤醒](REC-BATTERY.md#睡眠复测)，无线未可靠回连。入睡延迟未能单独归因。 |
| T8 | [焦点笔](REC-BLUETOOTH.md)离线超一分钟后自动回连，笔尖可切页。蓝牙面板不同步。触点键盘已通过断开重接，蓝牙键盘未测。 |
| T9 | 首次受采样目录干扰。复测前确认临时目录无残留，电源键唤醒后正常卸载、停止并自动重启，橙狐读盘 D8 通过。 |

设备汇总需结合原始记录。独占模式退出后显示进程报告 `status=1` 时，对照停机请求、关机前最后一帧和 `YUDI_GUEST_HALTED` 判定先后。同一次宿主启动内再次进入 macOS，内核缓存可能带入上一次的睡眠事件，按本轮起始时间切分。D7 把“已在运行”判成失败时，核对同一时刻的服务状态、连接和输入事件。

电脑端 P1 至 P9 沿用首次离线批次。后续 V0、V1、V2、V3、V4、V6、V8 通过。未重跑 V5 压力测试，V7 无本轮结果。

## 一、电脑端

```sh
python3 tools/accept/pc.py                                  # 离线，约需 go、gcc、clang、libdrm-dev
sudo -E STATION=/path/to/station python3 tools/accept/pc.py --vm   # 加上虚拟机
```

虚拟机部分先按 [tools/bench](../tools/bench/README.md) 搭好环境，蓝牙另需 `tests/test_rec_bluetooth.py` 开头列出的软件。结果表在 `out/accept/pc.md`，每项的完整输出在同目录的 `编号.log`。可用 `--only P2 V7` 重跑指定项。

**期望：** `FAIL=0`。`V` 开头的有 `SKIP` 时看说明补齐环境。**有 `FAIL` 就不要装包。**

| 编号 | 内容 | 编号 | 内容 |
| --- | --- | --- | --- |
| P1 | 装配后的脚本互相匹配 | V0 | 蓝牙断线重连与进程重启 |
| P2 | GPU 变慢、丢任务时显示不退出 | V1 | 键盘、鼠标、笔、电量 |
| P3 | 面板租约与扫描输出 | V2 | 系统睡眠与唤醒 |
| P4 | 电量、低电量关机、电源键 | V3 | 磁盘 |
| P5 | 无线驱动与连接日志 | V4 | 安卓文件共享 |
| P6 | 声音读取端 | V5 | 内存压缩 |
| P7 | 扬声器采集脚本 | V6 | 声音通道逐帧比对 |
| P8 | 平板汇总脚本 | V7 | 开放、WPA2、WPA3 |
| P9 | 组件清单 | V8 | 八核大小核分组下的睡眠 |
| P10 | 声音设备安装脚本 | V9 | 无线状态丢失、连续切网、宿主停顿 |
| V10 | macOS 侧的蓝牙串口、大量收发、芯片重启 |
| V11 | 苹果触控板驱动认领键盘盖 |
| V12 | 苹果 USB 驱动读写模拟 U 盘并拔出 |
| P11 | 无线状态丢失与迟到 | P12 | 橙狐声卡准备脚本 |
| P13 | 触控板原始触点 | P14 | USB 自动交接 |
| P15 | 无线信号强度与速率 | | |

## 二、构建与装包

按[面板直显的离线装配](../tools/boot-menu/panel/README.md#离线装配)执行。这批需要重新编译 **KC、`yudi_gpu.ko` 与同轮的 `xnu.ko`、`yudi-native-display`、`yudi-bt`、`wpa_supplicant`**。KC 现在是十个驱动，新增的 `XnuShm` 按[声音](REC-SOUND.md#构建与安装)编译，`XnuBluetooth` 按源文件语言分别编译 `XnuBluetooth.cpp` 和 `QbtTty.c`（后者使用 `--c-recipe bsd/DEVELOPMENT/bsd_init.o.json`），并加上 `-I` 指向其目录和 `xnu-patches/include`。最后是 [`XnuUsb`](REC-USB.md#构建)。三者依次放在末尾。宿主程序 `xnu-usb` 也按该节编译，放进装配输入的 `service/`。声音插件按[声音说明](REC-SOUND.md#构建与安装)构建，不进运行包。脚本由装配器从当前源码带入。宿主内核和显卡驱动没有改动。

**核对桌面包与工作盘驱动配套。** [直显装配](../tools/boot-menu/panel/README.md#离线装配)已包含下面的刷新步骤，执行过就直接核对输出。 `assemble.py` 以旧底包为基础，产物带的是旧驱动的信任缓存，而工作盘已安装 `c040d282`。直接使用会加载不了驱动，进不了桌面。

```sh
G=tools/gpu-native
KIT=$(ls -d "$W"/runtime/releases/kit-*)
python3.11 -IB "$G/launch/refresh-metal.py" "$KIT" "$BUILD/metal/out" \
    "$BUILD/metal.tgz" "$APPLE_MEMBER" "$W/refresh"
```

**只使用 `$W/refresh/desktop`。** 工作盘已是新驱动，不要再执行其中的 `install`。`BUILD` 和 `APPLE_MEMBER` 沿用[驱动更新](../tools/gpu-native/launch/README.md#更新现有直显桌面的编译缓存)时的产物。

编译无线访客驱动时，使用本轮 `stage.py guest` 生成的 `controller-abi.py` 重新生成接口表。检查 `station-decline.inc` 不再包含 `getRATE` 和 `getRSSI`，避免旧表重复声明。

装包前在 `$W/refresh/desktop/releases/kit-*` 内核对。搜索应命中，`cmp` 应以 0 退出。

```sh
grep -c 'join request rc=' firmware/kc.bin
grep -c 'YUDI_PANEL_SLOW' rec/yudi-native-display
grep -c 'YUDI_POWER_LOW' rec/yudi-bt
grep -n 'run|keep)' rec/yudi-bt.sh
grep -n 'action=keep' start-main.sh
grep -n 'yudi_amp=1' boot-probe.sh
grep -n 'rec_audio=1' boot-probe.sh
grep -c 'XnuShm: ' firmware/kc.bin
grep -c 'XnuBluetooth: controller' firmware/kc.bin
grep -c 'XnuInput: trackpad' firmware/kc.bin
grep -c 'XnuUsb: controller started' firmware/kc.bin
grep -ac 'SCAN passive=1' rec-wifi/wpa_supplicant
cmp "$W/service/wpa_supplicant" rec-wifi/wpa_supplicant
cmp "$W/service/xnu-usb" rec/xnu-usb
grep -c 'XnuInput: power key' firmware/kc.bin
grep -o 'c040d282[0-9a-f]*' guest/TurnipMetal.json | head -n 1
```

- 新的 `boot.img` 若与平板当前 `boot_a` 摘要相同，不用刷写。
- **本轮保留上一版 `kit-5ef7dfb1d6477075` 作为退路。** 它与新包使用同一份 `boot_a 95e949c6` 和同一个工作盘驱动，换回时只需切包。备份 macOS 里的重要文件。

## 三、平板端

先推送两个脚本。它们只读取信息，不修改平板。

```sh
adb push tools/accept/device.sh tools/boot-menu/audio-work/speaker-probe.sh /data/local/tmp/
```

macOS 运行期间随时可以汇总当前会话，做完一组就跑一次：

```sh
adb shell sh /data/local/tmp/device.sh
```

按表中从上到下的顺序执行。**T2 失败就停止并换回旧包。** T9 会关机，所以排在后面。

| 编号 | 操作 | 期望 | 判定 |
| --- | --- | --- | --- |
| T1 | 安卓里放着音乐，运行 `adb shell su -c 'sh /data/local/tmp/speaker-probe.sh'`。重启到橙狐解锁后，运行 `adb shell sh /data/local/tmp/speaker-probe.sh` | 两次都输出 `YUDI_SPEAKER_PROBE`，安卓那次 `playing` 大于 0 | 人工，保存两个输出目录 |
| T2 | 从橙狐选择 macOS，冷启动到桌面 | 桌面、触摸、指针、菜单栏电量正常，流畅度与当前版本相当 | D1、D4、D7、D8、D10、D11 |
| T3 | **先不要睡眠。** 从 Wi-Fi 菜单连接一个 WPA2 网络，打开网页 | 能连上，网页能打开 | D6 显示 `upper=8` 且 `rc=0`，加人工 |
| T4 | 依次：换一个网络再换回、故意输错一次密码再输对。有条件再测 WPA3 | 每次最终都能上网，输错时提示失败，不会卡死 | 人工 |
| T5 | 拔掉充电线等 10 秒，再插上等 10 秒 | 菜单栏在电池和接电之间切换 | D4 的变化次数增加 |
| T6 | 执行 `pmset sleepnow`，熄屏后等满 1 分钟再唤醒。共 6 次：键盘 2 次、电源键 2 次、**双击屏幕 2 次**。单击不会唤醒，固件只识别双击 | 每次都亮屏并能解锁，之后 Wi-Fi 自动连回 | D1、D3、D13，加人工。记下 Wi-Fi 恢复的大致时间 |
| T7 | 在 macOS 终端执行 `killall AMPLibraryAgent; pmset sleepnow`，与 T6 比较从熄屏到睡眠的时间 | 核对进程是否已退出及同轮其他通知超时，记录两次间隔。进程仍在时不能作归因 | D3a，加人工 |
| T8 | 键盘关闭 1 分钟再打开，笔同样做一次。然后运行下方两条命令，每条之后等 30 秒 | 键盘和笔都自动连回。强制结束后蓝牙自行恢复 | D7 显示已恢复 2 次，D7a，加人工 |
| T16 | **重点。** 睡眠超过 1 分钟后唤醒，不碰 Wi-Fi，等 30 秒打开网页。共 5 次。再保持联网使用 20 分钟 | 每次自动连回，期间不掉线，`en2` 一直在 | D6a 的次数等于睡眠次数 |
| T17 | 从 Wi-Fi 菜单在开放和 WPA2 网络之间直接切换 6 次，不先断开 | 每次都能上网 | 人工，失败时看 D6b |
| T12 | 亮屏时短按电源键，等 1 分钟，再短按一次 | 第一次熄屏，第二次亮屏 | `*.power.log` 依次有 `YUDI_KEY_POWER sleep` 和 `wake`，D3 |
| T13 | 在 macOS 中安装声音插件，再打开系统设置的声音页 | 输出设备里有“平板扬声器” | `YUDI_SOUND installed`，D12 |
| T14 | 播放一段音乐，分别按机身、键盘盖的音量加、减和静音，按住音量加 2 秒 | 出现系统音量提示并变化，按住时连续变化，播放进度正常走动。没有声音 | 人工 |
| T15 | 黑屏时按音量键 | 不会亮屏 | 人工 |
| T9 | 执行 `pmset sleepnow`，确认熄屏 1 分钟后按电源键唤醒，再运行 `adb shell touch /tmp/yudi-recovery-live/stop` | macOS 正常关机，平板自动重启 | 重启进橙狐解锁后带工作盘路径运行 `device.sh`，D8 |
| T25 | 连上 Wi-Fi 后，按住 Option 点菜单栏的 Wi-Fi 图标，记下 RSSI 与发送速率。走远几米，约 10 秒后再看 | 信号格与 RSSI 随距离变化，近处约 -40 到 -60，远处更低。速率不为 0 | 人工，可附截图 |
| T22 | 键盘盖触控板：单指移动、轻点、按下、双指滚动、**双指缩放**（在“预览”或浏览器里）、三指或四指切换桌面。打开系统设置的触控板页，改一项再试 | 缩放可用，设置页能识别触控板，选项生效 | D15，加人工。不好用时建立 `/data/adb/yudi-trackpad-classic` 退回，并记下哪个手势不对 |
| T23 | 插入一个 U 盘，复制一个 500 MB 以上的文件到 macOS，再复制回去并核对，推出后拔下。之后再插一次 | 访达里出现 U 盘，内容一致，记下速度 | D16。提示 `REPLUG` 时重新插拔一次 |
| T24 | 可选。依次插 USB 键盘或鼠标、手机（打开 USB 网络共享）、网卡 | 能用即可，记录型号和结果 | D16，加人工 |
| T19 | 其余蓝牙项目完成之后。按[原生蓝牙](REC-BLUETOOTH.md#交给-macos-自己的蓝牙)切换，重新启动 macOS，打开系统设置的蓝牙页 | 开关为开，控制中心与它一致。能搜到附近设备 | D14。失败时在 macOS 执行 `log show --last 10m --predicate 'process == "bluetoothd" OR process == "BlueTool"' > ~/bt.txt`，带回文件 |
| T20 | 原生方式下依次配对键盘、鼠标、焦点笔，各用一分钟。关开一次蓝牙。睡眠一次再唤醒。有耳机时配对并放一段音乐 | 设备能用，开关有效，唤醒后自动连回。笔有压感 | 人工，D14。耳机只记录结果 |
| T21 | 执行 `native off` 换回，重新启动 | 安卓配对的键盘和笔仍能自动连接 | D7 |
| T18 | 单独一次启动，放在所有项目之后。橙狐解锁后不进 macOS，推送并运行[声卡准备脚本](REC-SOUND.md#在橙狐里准备声卡)，结束后重启 | `YUDI_CARD_READY`，`amps=8`。全程没有声音 | 带回终端输出和 `/tmp/yudi-card/report.txt`。橙狐若自行重启，也请记下 |
| T10 | 可选。不插电用到 3% | 约半分钟内自动关机，下次启动磁盘正常 | D5 |
| T11 | 可选。按[组合负载](VALIDATION.md)跑一轮 | 与 [cc0101a](../tools/boot-menu/panel/README.md#组合验收-cc0101a) 相当，无黑屏 | D1、D2、D8、D9 |

T8 的两条命令。每次会话最多自动恢复 3 次，不要多做：

```sh
adb shell 'kill -9 $(cat /tmp/yudi-bt/bluetoothd.pid)'
adb shell 'kill -9 $(cat /tmp/yudi-bt/radio.pid)'
```

## 四、汇总脚本的判定

| 编号 | 看什么 | 不通过时先查 |
| --- | --- | --- |
| D0 | 有没有内核日志。没有就不做任何判定 | 会话是否正常启动 |
| D1 | 面板已启动，无 KMS 故障、`YUDI_PANEL_NEXT:` 或显示进程异常退出记录 | `*.native.log` 最后 50 行 |
| D2 | 出现过 GPU 变慢时，之后是否仍在翻转。`NONE` 表示没有遇到 | 同上 |
| D2a | 候选帧校验不一致后，实际帧号是否继续前进。缺少帧表时只提示核对 | 对照 `*.frames.csv`、`YUDI_PANEL_HASH` 与后续 `outcome=abandoned` |
| D3 | 睡眠与唤醒、熄屏与亮屏次数相等 | `*.kernel.log` 中最后一次 `system sleep` 之后的内容 |
| D3a | 有程序没有答复睡眠通知 | 记录程序名 |
| D4 | 宿主发出电量，macOS 也收到 | `*.power.log` |
| D5 | 低电量请求关机后，有正常停机记录 | `*.power.log` 与 `*.kernel.log` |
| D6 | 最近一次加密网络请求是否被驱动接受 | 见下方 |
| D6a | 连接是否自行中断。每次睡眠唤醒计一次属正常 | `*.kernel.log` 中 `port retired` 前后 |
| D6b | 切网时离开、放弃连接或扫描失败 | 整行发回 |
| D7 | 蓝牙启动，异常退出后恢复 | `*.bt.log` |
| D7a | 串口没有丢失或错乱的数据 | `/tmp/yudi-bt/radio.log` |
| D8 | 两个内核都没有崩溃，没有耗尽内存 | 完整保留 `*.kernel.log` |
| D9 | 没有 GPU 故障 | 同上 |
| D10 | 橙狐退出后，宿主可用内存不低于约 586 MiB | `*.solo.log` |
| D11 | 八个核心分成大小两组 | 新包的 `boot-probe.sh` 是否含 `yudi_amp=1` |
| D12 | 声音用的共享内存已就绪 | 新包的 `boot-probe.sh` 是否含 `rec_audio=1` |
| D13 | 触摸驱动已打开双击唤醒，并显示使用次数 | `*.power.log` 里 `YUDI_TOUCH_WAKE` 一行 |
| D15 | 触控板由 macOS 识别手势 | 显示程序日志 `YUDI_TRACKPAD_` 一行，内核日志 `XnuInput: trackpad` |
| D16 | USB 设备交给 macOS 的次数 | `*.usb.log` |
| D14 | 芯片已交给 macOS | `/tmp/yudi-bt/radio.log` 与内核日志中的 `XnuBluetooth` |

日志都在 `工作盘.yudi/visible-ab/` 下，文件名以 `zero-diag-recovery-` 开头。

**WPA2 仍连不上时，D6 能区分故障在哪一层：**

- `NONE` 表示未见加密连接请求。若已经点击连接，核实本次 KC 和日志覆盖范围，再检查 `airportd` 及驱动入口。仅凭缺少日志不能判定具体原因。见[冷启动复测](REC-WIFI-NATIVE.md#wpa2-个人版关联失败)。
- `FAIL`，`rc` 不是 0：驱动拒绝了，把整行发回来，按 `lower`、`upper`、`cipher` 修改。
- `LOOK`，`rc=0` 但上不了网：请求已交给宿主，问题在关联或取地址，附上 `*.wifi.log`。

## 五、要带回来的结果

1. `out/accept/pc.md`。
2. 每次运行 `device.sh` 的输出。
3. T1 两次的 `report.txt` 和 `mixer-*.txt`。
4. 下表。`FAIL` 和 `LOOK` 的项附上对应日志。

| 编号 | 结果 | 现象 |
| --- | --- | --- |
| T1 安卓、橙狐 | | |
| T2 冷启动 | | |
| T3 WPA2 | | |
| T4 切换与错误密码 | | |
| T5 插拔电源 | | |
| T6 睡眠 6 次 | | Wi-Fi 恢复约　　秒 |
| T7 睡眠延迟 | | 之前　　秒，之后　　秒 |
| T8 蓝牙 | | |
| T9 关机 | | |
| T16 唤醒后自动回连 | | |
| T17 直接切网 | | |
| T12 电源键 | | |
| T13 声音设备 | | |
| T14 音量键 | | |
| T15 黑屏时的音量键 | | |
| T25 Wi-Fi 信号与速率 | | |
| T22 触控板手势 | | |
| T23 U 盘 | | |
| T24 其他 USB 设备 | | |
| T19 原生蓝牙开关与搜索 | | |
| T20 原生蓝牙配对与使用 | | |
| T21 换回原方式 | | |
| T18 橙狐声卡 | | |
| T10 低电量 | | |
| T11 组合负载 | | |

汇总脚本不输出网络名称和密码。采集目录的 `files/` 是小米原厂配置，完整日志可能含设备信息，两者都不要提交到仓库。

## 换回旧包

对 `e5843ee3` 的原生蓝牙测试，先正常关机并在橙狐执行[切回命令](REC-BLUETOOTH.md#交给-macos-自己的蓝牙)。若需整包回退，本轮可切回 `kit-5ef7dfb1d6477075`。如果这次刷写过 `boot_a`，同时恢复 `95e949c6`。工作盘和其中的驱动不用更换。**不要直接换回更早的 `kit-880251d57b0e5121` 或 `kit-1579ce06ba0c66a7`，** 它们配的是旧驱动，须先用维护包恢复 `c88a666a`。黑屏但 ADB 可用时，先运行 `device.sh` 并取回日志，再执行 `adb shell touch /tmp/yudi-recovery-live/stop` 正常关机，不要直接长按电源键。
