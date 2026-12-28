# 独立模式挂起后的电量恢复

这是一份**离线候选**。八件首取包和当前桌面都没有被替换。候选复用 [电量上报](REC-POWER-WAKE.md) 的采样线程、输入通道与访客驱动，仅改变显示桥中的电量采样和交付时机。未改动绘制或上屏代码。

## 能从现场确认什么

会话 `recovered18101` 的两次宿主采样相隔约 290 毫秒，中间的访客采样和两端宿主采样落在同一 Unix 秒。宿主显示 `+0800`，访客为 `+0000`。依 [时钟核对约定](REC-CLOCK-RESUME.md)，相对偏差范围约为 ±1 秒。缺独立参考和成对的挂起前后记录，无法确认绝对时间，也没有据此调整系统时钟或时区。

工作盘配套 `1b570cd7`、八件首取 `ee622f63` 和 `69a5f3e2` 的输入收据均配有电量通道 `power-wifi15-v1`、桥 `95eb5695` 和桌面 KC `65cd6ba2`。安装包身份只能说明带了该路径，不能说明实机传感器已提供原生电池所需字段。

以下几种现象要分开记。

- 锁屏壁纸按空闲策略停动后，触摸可继续。仅凭壁纸静止不能认定系统挂起。
- 同一宿主采样进程中，`CLOCK_BOOTTIME` 与 `CLOCK_MONOTONIC` 的差值增加超过 2 秒，表示宿主检测到了挂起间隔。访客收到 `YudiPowerSuspendGap` 时，可能已过去一个采样周期。单凭它不能确认 XNU 完成了一次睡眠和唤醒。
- 进程退出、重启或会话更换会打断采样连续性。新进程第一条记录只建立基准。访客是否闪退要结合原会话存活、启动 ID 与故障记录独立判断。没有样本时状态未知。
- 访客原有规则仍生效。主客 UTC 相差超过 10 秒时，抑制可能过期的电量。有效期 45 秒，到期通过既有检查撤销状态。缺失的电量不显示为 0%。

## 修复与证据

[原采样器](../tools/boot-menu/power-wake/host.h) 会丢弃耗时超过 1 秒的传感器读取结果。若读取恰好跨过挂起，旧版仍需等下一个 15 秒周期。另一个问题是挂起标志仅保存在当前样本里。突发阻塞使单槽被覆盖、写入 32 字节只完成前 11 字节，或排队满 15 秒时，原标志都会遗失。

[候选生成器](../tools/boot-menu/power-wake/workday/stage.py) 保留所有过期及一致性检查。出现新挂起间隔且首份读数无法构成原生电池时，1 秒后额外读取一次，然后恢复原周期。若系统持续缺字段，不会反复加速。挂起时间随最新读数保存在同一把锁内。输入线程只随新鲜样本补发最近一次提示，完整写入后即停止补发，满 45 秒直接丢弃。期间多次挂起只保留最近一次。没有回放旧电量或按键，也没有增加服务、线程或定时唤醒。完整写入并不代表客体已确认消费。

用合成电源属性、时钟和写入故障执行实际 `yp_sample_loop` 与 `yp_drain`，把字节流交给现有 `YudiPower::event`。IOKit 在离线测试中由已有替身承担。表中时间为模拟采样间隔，无法代表传感器和图形主循环在真机上的延迟上限。

| 条件 | 旧路径 | 候选与访客回放 |
|---|---|---|
| 正常静置 | 无提示 | 15 秒周期，0 次挂起提示 |
| 读取跨过模拟 8 小时挂起 | 15 秒后恢复有效电量 | 首条未知，1 秒后恢复 40%，提示 1 次 |
| 首条未消费后被覆盖 | 丢提示 | 新读数随附 1 次提示 |
| 输入短写 11 字节 | 丢提示 | 沿用输入修复记录，下一完整读数随附 1 次提示 |
| 首条等待满 15 秒 | 丢提示 | 丢弃旧读数，下一条新读数随附 1 次提示 |
| 45 秒都未交付 | 未单独执行旧版 | 新读数有效，过期提示 0 次 |

六项回放退出时电池对象及注册表均已释放。上述结果未证明真机挂起、菜单栏电量或访客睡眠恢复。

## 离线复现

在主仓执行。需要本地固定版 Anland 和 Vulkan 头、AArch64 GCC、已有八件安装器及原联合电量包。用独立的输出目录，候选拒绝覆盖已存在的输出。第一次使用空工作区时自行准备对应版本的离线输入。测试不会连接平板。

```sh
p=out/rec-workday-power-1228
kit=out/rec-storage-first-image/installer
mkdir -p "$p"
export TMPDIR="$PWD/$p"
python3 -IB tests/test_rec_workday_power.py --baseline
python3 -IB tests/test_rec_workday_power.py
nice -n 15 python3 -IB tools/boot-menu/power-wake/workday/stage.py \
  "$kit" out/rec-shift-1228/power out/native-recipe-test/anland.git \
  out/ports-20261212/deps/usr/include "$p/delta" \
  --desktop out/rec-airfix-1228/native/guest out/rec-desklife-1228/ui
python3 -IB tests/test_rec_workday_power_pair.py "$kit" \
  out/rec-storage-first-image/prepared/kit-ee622f63c85f22ac.tar.gz "$p/delta"
```

本轮 `before.log` 留有前五种原版结果，`after.log` 为六种候选回放，`build.log`、`delta/check.json` 和 `pair.log` 对应真实交叉编译和配对。固定的原版 `host.h` 摘要以 `b9968cbb` 开头。候选仅接受该版。实际 ARM64 桥 `177d2812ea4c` 已通过原运行库 ABI 与输入校验，基础电量 KC `7314573f` 和最终桌面 KC `65cd6ba2` 保持不变。对八件包实际负载取摘要，再在内存里仅替换收据的电量锁及桥身份，`rec-wlan.py` 的 `route-v2` 绑定通过。旧二进制、新旧混用收据、旧安装器三组错配均被拒绝。

## 下一步装配

四件增量分两组。下轮在新的安装器副本内投影 `delta/rec/tools/boot-menu/power-wake/{host.h,joint.lock.json}`，同步重建安装器 `SHA256SUMS` 和相关发布清单。电量输入包在原基础 KC 旁换入 `delta/power/{display-bridge,power.json}`。通过原 `prepare.py --rec-power` 及对应桌面选项重新生成整个运行包及 `REC-INPUT.json`，核对实装桥身份。不要仅在现有包中替换二进制。旧包保留作恢复。

本轮没有生成新运行包，也没有启动平板。实机应保留同一会话的供电字段、两侧 UTC、宿主挂起间隔、注册表提示及进程身份，分别核对锁屏静置和实际挂起后重获读数的时机。若现有硬件没有 `charge_now` 或 `charge_full`，仅判定能取到的独立属性，原生电池项保持未验证。
