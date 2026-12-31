# 唤醒后继续输入与联网

**离线候选，尚未刷入。** 本页记录从 [无线回执版](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-RETURN-PATH.md) 继续升级的过程。[当前原生桌面](CURRENT.md#26b123-开发基线)另有启动流程。此版依赖现成的本机橙狐构建输入、已核对的配套文件和私有设备数据，公开源码可单独跑合成用例。

## 适用范围

同一份输入报告里，实体键和修饰键可能按相反顺序到达。唤醒后切换输入法、保存和切换窗口都会受到影响。此版在既有键盘与笔恢复行为上加入[按键顺序修复](REC-KEYBOARD-DAY.md)。扫描和首次连接使用[包含休眠的时钟与原请求截止时间](REC-WORKDAY-WIFI.md)，保留租约有效且已确认的连接。已经投递到共享槽的回执仍需访客核对。

| 组件 | 前版离线对照 | 本次离线候选 |
| --- | --- | --- |
| 橙狐 recovery.img | `775702c1` | `5ac36f4c` |
| 运行包名开头 | `kit-5d068dac` | `kit-ed83a6da` |
| 输入程序 | `574de2f9` | `cc13d63a` |
| wpa_supplicant | `4a497859` | `04c7a4a3` |
| 桌面 KC | `2ee97748` | 不变 |
| 访客核数、启动探针、xnu.ko | 八核、原探针、原模块 | 不变 |

实机此前记录的组合是另一套。见[内存启动检查](REC-FIT-START.md)。本次没有改 Boot、内存策略、显示提交或图形驱动。单独的[USB 播放与输入](REC-WORKDAY-AUDIO.md)、[电量恢复](REC-WORKDAY-POWER.md)仍需配对，不能把单个程序换进此包。

## 离线复现

需先备齐前版的 `out/rec-wifi-path-1228/final` 及其构建依赖。复用同一版橙狐、原工具和 AVB 测试密钥配置。构建器会检查输入摘要。下列命令从仓库根执行，已有对应输出时直接用已核对的文件，保留原目录。

```sh
python3 -IB tests/test_rec_wake_joint.py -v
python3 -IB tools/boot-menu/keyboard-day/stage.py out/rec-keyboard-day/build
python3 -IB tools/boot-menu/wifi/workday/stage.py \
  out/rec-wifi-address/station out/rec-wifi-path-1228/station \
  out/rec-workday-wifi-1228/station
p=out/rec-wake-joint-1228/final
nice -n 15 python3 -IB tools/boot-menu/wake-joint/kit.py "$p"
nice -n 15 python3 -IB tests/test_rec_wake_joint_kit.py "$p"
```

全量构建仅向新的私有目录写入。构建器核对上一版镜像和原始 CPIO，按成员名和等长内容更新启动脚本与输入程序，再解包比对 18 项，验证新旧镜像、安装器和运行包。投影目录中的无线程序和脚本用同一份清单核对。安装器按完整的启动脚本、输入程序、无线组件和 KC 配对，单凭相同 KC 不能选版。实际设备的磁盘、固件与镜像不得放入源码导出。

本轮 `build.json` 记录新镜像和运行包摘要，`selection.json` 记录离线切换。运行包 80 个文件中只改变两份 REC 输入记录与无线程序。完整包 86252008 字节，模拟升级传输 411686 字节。新旧镜像与运行包交叉组合、输入混装、缺件、忙碌和过期确认均被拒绝。切换中断后可接续，已在临时目录走完旧版恢复。硬件预检使用替身，未验证平板上的实际分区写入与启动。

## 硬件窗口

1. 确认当前 Boot、橙狐与运行包的完整身份及成套恢复件。单独验证内存版时保持它自己的桌面配套。
2. 单独测试本页组合，记录真实挂起和锁屏静置的差异。验证中英文切换、保存、切换窗口、笔落点和热插拔，确认没有粘键。
3. 唤醒后检查热点列表、已确认连接的租约、DNS 和实际网页请求。观察超期的首次连接能否重新发起，核实同意范围内的网络切换。
4. 如需恢复，选回设备上原有的成套镜像和对应运行包。表内前版只用于离线对照，不假设它曾在设备上运行。
