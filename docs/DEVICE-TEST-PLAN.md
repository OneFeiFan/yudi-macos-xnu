# 批量测试手册

适用于 2027 年 1 月 1 日的显示、低电量关机、电源键唤醒、无线与蓝牙看护改动。最近实机包为 `5ef7dfb1`，完整渲染组合结果来自 `bd791bc2`。声音通道仅在虚拟机内跑通，macOS 平板端尚未接入实体扬声器。

结果分四种：`PASS` 通过，`FAIL` 失败，`LOOK` 需要人确认，`NONE` 或 `SKIP` 没有测到。没有测到不能算通过。

## 2027-01-01 实机记录

- `1d100e9b` 进桌面后，蓝牙守护进程和无线进程分别退出，看护程序两次拉起成功。WPA2 关联仍返回 `-3903`，见[冷启动复测](REC-WIFI-NATIVE.md#wpa2-个人版关联失败)。Safari 多窗口负载约 46 秒时，显示进程取第 5772 帧失败并退出。正常关机并回退后，在宿主模块中增加一次复核和有界退回，连续不一致仍报错。
- `5ef7dfb1` 通过 T3，原生 `en2` 完成 WPA2 关联、取址与 HTTPS 访问。详见[连接实测](REC-WIFI-NATIVE.md#wpa2-个人版实机修复)。
- `bd791bc2` 只替换宿主 `xnu.ko` 及配套摘要。Safari 240 秒、10 轮窗口操作、两段 22 秒 4K Main10、锁屏静置、解锁后 90 秒 Safari 与视频重叠均已完成。未再发生显示退出，也未再次触发帧校验不一致。坏帧处理分支由离线回放覆盖。
- 测试窗口关完后，在等待输入的静态页面上提前标记了 `interaction active`，触发一次停帧记录。现场像素与帧号相符，下一次点击后帧号继续递增。同一启动补采进入设置、切换电池与通用，均正常。下次将等待输入标为 `idle`，发出实际操作时再切到 `active`。锁屏静置在该轮只测了面板熄屏和唤醒，未覆盖 T6 的系统睡眠。

## 补测结果

实机 T2、T3、T5、T9、T11 通过，T1、T6 未通过，T4、T7、T8 仍有分项待核对，T10 未测。通过的项目各自沿用对应版本。后续[停帧修复候选](../tools/boot-menu/panel/README.md#壁纸动画停帧)只通过电脑端回放与装配，不能沿用上一包的渲染验收。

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

## 二、构建与装包

按[面板直显的离线装配](../tools/boot-menu/panel/README.md#离线装配)执行。这批需要重新编译 **KC、`yudi_gpu.ko` 与同轮的 `xnu.ko`、`yudi-native-display`、`yudi-bt`**。脚本由装配器从当前源码带入。宿主内核和显卡驱动没有改动。

**装配后必须再配一次显卡驱动。** `assemble.py` 以旧底包为基础，产物带的是旧驱动的信任缓存，而工作盘已安装 `c040d282`。直接使用会加载不了驱动，进不了桌面。

```sh
G=tools/gpu-native
KIT=$(ls -d "$W"/runtime/releases/kit-*)
python3.11 -IB "$G/launch/refresh-metal.py" "$KIT" "$BUILD/metal/out" \
    "$BUILD/metal.tgz" "$APPLE_MEMBER" "$W/refresh"
```

**只使用 `$W/refresh/desktop`。** 工作盘已是新驱动，不要再执行其中的 `install`。`BUILD` 和 `APPLE_MEMBER` 沿用[驱动更新](../tools/gpu-native/launch/README.md#更新现有直显桌面的编译缓存)时的产物。

装包前在 `$W/refresh/desktop/releases/kit-*` 内核对，七条都要有输出：

```sh
grep -c 'join request rc=' firmware/kc.bin
grep -c 'YUDI_PANEL_SLOW' rec/yudi-native-display
grep -c 'YUDI_POWER_LOW' rec/yudi-bt
grep -n 'run|keep)' rec/yudi-bt.sh
grep -n 'action=keep' start-main.sh
grep -n 'yudi_amp=1' boot-probe.sh
grep -o 'c040d282[0-9a-f]*' guest/TurnipMetal.json | head -n 1
```

- 新的 `boot.img` 若与平板当前 `boot_a` 摘要相同，不用刷写。
- **保留当前可用的 `kit-aaa9218a04a43e63` 作为退路。** 它与新包使用同一份 `boot_a 95e949c6` 和同一个工作盘驱动，换回时只需切包。备份 macOS 里的重要文件。

## 三、平板端

先推送两个脚本。它们只读取信息，不修改平板。

```sh
adb push tools/accept/device.sh tools/boot-menu/audio-work/speaker-probe.sh /data/local/tmp/
```

macOS 运行期间随时可以汇总当前会话，做完一组就跑一次：

```sh
adb shell sh /data/local/tmp/device.sh
```

按顺序执行。**T2 失败就停止并换回旧包。** T9 会关机，放在最后。

| 编号 | 操作 | 期望 | 判定 |
| --- | --- | --- | --- |
| T1 | 安卓里放着音乐，运行 `adb shell su -c 'sh /data/local/tmp/speaker-probe.sh'`。重启到橙狐解锁后，运行 `adb shell sh /data/local/tmp/speaker-probe.sh` | 两次都输出 `YUDI_SPEAKER_PROBE`，安卓那次 `playing` 大于 0 | 人工，保存两个输出目录 |
| T2 | 从橙狐选择 macOS，冷启动到桌面 | 桌面、触摸、指针、菜单栏电量正常，流畅度与当前版本相当 | D1、D4、D7、D8、D10、D11 |
| T3 | **先不要睡眠。** 从 Wi-Fi 菜单连接一个 WPA2 网络，打开网页 | 能连上，网页能打开 | D6 显示 `upper=8` 且 `rc=0`，加人工 |
| T4 | 依次：换一个网络再换回、故意输错一次密码再输对。有条件再测 WPA3 | 每次最终都能上网，输错时提示失败，不会卡死 | 人工 |
| T5 | 拔掉充电线等 10 秒，再插上等 10 秒 | 菜单栏在电池和接电之间切换 | D4 的变化次数增加 |
| T6 | 执行 `pmset sleepnow`，熄屏后等满 1 分钟再唤醒。共 6 次：键盘 3 次、电源键 2 次、触摸屏幕 1 次 | 每次都亮屏并能解锁，之后 Wi-Fi 自动连回 | D1、D3，加人工。记下 Wi-Fi 恢复的大致时间 |
| T7 | 在 macOS 终端执行 `killall AMPLibraryAgent; pmset sleepnow`，与 T6 比较从熄屏到睡眠的时间 | 核对进程是否已退出及同轮其他通知超时，记录两次间隔。进程仍在时不能作归因 | D3a，加人工 |
| T8 | 键盘关闭 1 分钟再打开，笔同样做一次。然后运行下方两条命令，每条之后等 30 秒 | 键盘和笔都自动连回。强制结束后蓝牙自行恢复 | D7 显示已恢复 2 次，D7a，加人工 |
| T9 | 执行 `pmset sleepnow`，确认熄屏 1 分钟后按电源键唤醒，再运行 `adb shell touch /tmp/yudi-recovery-live/stop` | macOS 正常关机，平板自动重启 | 重启进橙狐解锁后带工作盘路径运行 `device.sh`，D8 |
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
| D7 | 蓝牙启动，异常退出后恢复 | `*.bt.log` |
| D7a | 串口没有丢失或错乱的数据 | `/tmp/yudi-bt/radio.log` |
| D8 | 两个内核都没有崩溃，没有耗尽内存 | 完整保留 `*.kernel.log` |
| D9 | 没有 GPU 故障 | 同上 |
| D10 | 橙狐退出后，宿主可用内存不低于约 586 MiB | `*.solo.log` |
| D11 | 八个核心分成大小两组 | 新包的 `boot-probe.sh` 是否含 `yudi_amp=1` |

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
| T10 低电量 | | |
| T11 组合负载 | | |

汇总脚本不输出网络名称和密码。采集目录的 `files/` 是小米原厂配置，完整日志可能含设备信息，两者都不要提交到仓库。

## 换回旧包

macOS 正常关机后，把当前选包换回 `kit-aaa9218a04a43e63`。如果这次刷写过 `boot_a`，同时恢复 `95e949c6`。工作盘和其中的驱动不用更换。**不要直接换回更早的 `kit-880251d57b0e5121` 或 `kit-1579ce06ba0c66a7`，** 它们配的是旧驱动，须先用维护包恢复 `c88a666a`。黑屏但 ADB 可用时，先运行 `device.sh` 并取回日志，再执行 `adb shell touch /tmp/yudi-recovery-live/stop` 正常关机，不要直接长按电源键。
