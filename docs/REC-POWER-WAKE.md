# 独立模式的供电与唤醒

以下是旧联合套件的离线记录。现行启动与停机流程见[原生桌面](../tools/gpu-native/launch/README.md)。

**离线实验，未安装。** 实验为访客提供来自 REC 的电量、供电情况和两侧 UTC 样本。默认安装保持原样。可选的联合构建把电量报告加入同一份键盘、笔和无线候选。系统是否在菜单栏显示电池、真实传感器提供哪些字段和实际休眠行为，均待平板确认。

## 为什么要补这一段

[启动检查](../tools/boot-menu/storage/preflight.sh)在图形交接前核对低电量。旧版 [XnuInput](../source/xnulinux/kexts/XnuInput/XnuInput.cpp) 处理触摸、笔和键盘，八个自有驱动没有将电池读数持续发布给访客的路径。因而开机时有足够电量，不能说明数小时后访客知道当前电量。这里没有认定设备曾因电池耗尽而崩溃。

Linux 的 FKI 实时时钟通过调用 812 提供给 XNU 的日历初始化。实际暂停是否触发 XNU 电源管理回调尚无证据。主机与访客可能一起偏时，核准绝对时间仍需[独立参考](REC-CLOCK.md)。本实验不改时、不触发休眠、不强制关机或连接网络。

## 数据如何进入 macOS

1. [宿主采样器](../tools/boot-menu/power-wake/host.h)在选装的现有显示桥进程内使用一个 128 KiB 栈的独立采样线程。每隔 15 秒读取固定的电源属性，使用 `CLOCK_BOOTTIME` 绝对截止时间，不要求定时唤醒设备。充电状态、是否装有电池和 USB 在线状态前后各读一次。前后冲突或采样跨越一秒时丢弃供电读数。图形循环只检查是否有新样本，无需等待传感器或互斥锁，没有新增服务。
2. [协议](../tools/boot-menu/power-wake/wire.h)每次传 4 条 8 字节记录，类型 `0x5942`，经原有 `input_in` 单写入者及 Linux64 调用 818 传递。保留原键盘的短写恢复。记录丢失、插入普通 HID 事件、跨序号或时间倒退都会使不完整样本失效。仅保留最新待发读数，不传电池序列号或完整设备信息。
3. [访客接收端](../tools/boot-menu/power-wake/guest.h)在 XnuInput 原轮询线程读取。有效时发布 `YudiBatteryPercent`、`YudiBatteryStatus`、`YudiUsbOnline`。缺失数据直接撤销对应属性，避免把未知当成 0% 或正在放电。
4. 仅当 `battery/charge_now` 和 `battery/charge_full` 有有效微安时数值，且 `present`、`status`、`capacity` 和 `usb/online` 支持一致判断时，才注册 `IOPMPowerSource` 子类。两项物理容量换算为毫安时，算出的百分比与电量差不得超过 2 个百分点。Linux `Documentation/power/power_supply_class.rst` 说明 `charge_counter` 可为负且无对应空满基准，不能代替 `charge_now`。K27 `IOKit/pwr_mgt/IOPMPowerSource.h` 的 `CurrentCapacity` 和 `MaxCapacity` 以 mAh 计量，不能填入百分比。若设备只导出百分比，保留原始属性，不能由此承诺系统电池图标。没有估算续航、可充电能力、临界阈值或循环次数。

## 唤醒后怎么判断

| 访客 XnuInput 的 IORegistry 属性 | 含义 |
|---|---|
| `YudiPowerHostUTC`、`YudiPowerGuestUTC` | 采样和接收时的 Unix 秒。超过 10 秒差异会撤下电量与电源对象，保留时钟诊断。延迟送达和日历偏差都可能触发。 |
| `YudiPowerUptime` | 宿主开机秒数，包含 Linux 挂起时长。 |
| `YudiPowerSuspendGap` | 相邻样本之间 BOOTTIME 相对 MONOTONIC 的差额增长超过 2 秒。只标记当前采样区间，不表示访客也经历了系统睡眠。 |

访客以 `mach_continuous_time` 计算 45 秒有效期，在既有轮询中约每 250 次检查。输入断开时主动撤销，若系统暂时拒绝移除电源对象则重试。轮询本身停止时无法即时清理。宿主暂停后若访客时钟也停止，最早只能在恢复轮询或收到新样本后观察。锁屏壁纸静止不能单独证明系统休眠。时差阈值和有效期是此实验的保护条件，没有测出真机误差。

## 离线复现

在主仓根目录，沿用已有配对工具的本地依赖。`KIT` 是同时包含 `kernel/` 和 `host/` 的安装器，`STOCK_KC` 为匹配原始解包集合，`DVM_TREE` 与 `NET_HEADERS` 沿用无线实验的 K27 开发树和 IONetworkingFamily-188 头文件。`ANLAND_GIT` 为包含指定提交的只读本地检出，`VULKAN_INCLUDE` 直接包含 `vulkan/` 和 `vk_video/`。

```bash
python3 -B tests/test_fox_power_wake.py
python3 -B tools/boot-menu/power-wake/stage.py \
  "$KIT" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$ANLAND_GIT" "$VULKAN_INCLUDE" \
  out/rec-power-wake/check.json
```

[回放](../tests/test_fox_power_wake.cpp)使用合成的供电文件、时钟和 IOKit 对象，运行读数代码、原记录写入、拆帧与发布逻辑。覆盖充放电、只有电量百分比、非法读数、普通按键插入、乱序旧帧、超时撤销、合成八小时挂起和 UTC 偏差。未模拟系统真实调度和物理传感器延迟。

[构建器](../tools/boot-menu/power-wake/stage.py)只向临时副本投影。实编 AArch64 桥按原 B13 归档核对动态依赖、版本和符号，保留笔和显示桥 ABI。arm64e 侧与基准另七个驱动共同链接，通过已有托管内核验证。额外核对电源类 273 个虚函数槽，只有 0、1、7 指向本驱动实现，其余与内核父类一致。生成核对回执后清理临时产物。单独运行 `stage.py` 只用于核对，不能拿它生成的对象直接替换无线配套。

## 与无线、笔和键盘一同装配

按[无线菜单](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-MENU.md#组合安装与恢复)准备同一批输入。这里 `INSTALLER` 指含 `rec/tools/boot-menu/power-wake/` 的 B13 安装目录，`PEN` 是该次链接的笔和键盘目录，`ROUTE_KC` 是 WIFI-15 的输出。进入主仓根目录，沿用上节的开发依赖。输出路径必须是全新的目录。

```bash
set -eu
POWER="$PWD/out/workday-power"
python3 -B tools/boot-menu/power-wake/joint.py \
  "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$ANLAND_GIT" "$VULKAN_INCLUDE" \
  "$PEN" "$ROUTE_KC" "$POWER"
python3 -IB "$INSTALLER/prepare.py" --rec-state "$STATE" --firmware "$FIRMWARE" \
  --output "$PREPARED" --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$IMAGE" "$PEN" "$SCAN" \
  --rec-wlan "$ROUTE_KC" --rec-files --rec-power "$POWER"
python3 -IB "$INSTALLER/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$PREPARED"
```

本例用带文件菜单的橙狐。安装器先验证原桥、输入和 WIFI-15，最后只更新临时装配目录内的 `firmware/kc.bin` 与 `bin/display-bridge`，记录新的输入对象并保留前身摘要。`--rec-power` 不接受单个文件。省略它就保留原供电行为。KC、宿主桥与构建回执由 [joint.lock.json](../tools/boot-menu/power-wake/joint.lock.json) 固定。摘要不同应先核实输入、ABI 与构建过程。锁定清单用于一致性检查，不能代替来源核验。

本地参考输出为 KC `7314573f`、宿主桥 `95eb5695`。八个驱动共同链接，除 XnuInput 外，另七个驱动的可加载段逐段匹配 WIFI-15，比较排除了 `__LINKEDIT`。输入路径同时检查了笔、键盘和电源标志。未解决的网络类第 16 槽兼容性需要实机证据。旧启动包 `8d06210d` 和新包 `6e924934` 使用相同恢复镜像 `55c110bc`。离线更新复用 79 个文件中的 75 个，只更换桥、KC、启动摘要检查和输入记录。选择中断、过期确认、忙碌拒绝和恢复均通过。可在 `Pair.test_local_update` 设置 `YUDI_REC_CHANGE=power`、`YUDI_REC_RENEW_IMAGE` 为同一镜像目录、`YUDI_REC_COMBINED` 为新包的上层目录、`YUDI_REC_PREVIOUS` 为旧包目录复核。

检查输出中的 `power=power-wifi15-v1` 和 `wifi=route-v2`。这些值仅代表配套完整。上机后还须对照充放电、拔插、锁屏唤醒和[时钟核对](REC-CLOCK-RESUME.md)，记录原生电池属性是否出现、过旧读数是否撤销、无线及键盘能否恢复。出现退化时选回原启动包。如同时更换橙狐，应按[恢复步骤](REC-OFFLINE-RECOVERY.md)同时换回对应镜像。
