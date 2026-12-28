# 独立模式时间检查

适用于 OrangeFox 已交接桌面的 yudi。检查脚本只读，无需联网，不校时，不修改启动流程。实机运行包 `1b570cd7` 的一组有效窗口为 290 ms，三次 Unix 秒值相同。访客使用 +0000，宿主使用 +0800。相对偏差在 ±1 秒内，缺少独立 UTC 参考。保留用户时区设置。

## 为什么要单独看 UTC

旧版恢复日志中，Fox 先读取 `/sys/class/rtc/rtc0/since_epoch`，再用 `/persist/time/ats_2` 校正。本地显示时间从 17:58:01 变成 19:51:06。记录表明校正发生过，无法据此判断哪个值符合真实 UTC。仅比较裸 RTC 和访客、或把宿主和访客时间相同当作校时完成，都可能误判。

| 环节 | 代码和可确认的行为 |
|---|---|
| REC 宿主 | 本地 FKI 配置开启 `CONFIG_RTC_HCTOSYS=y`，设备为 `rtc0`。这不保证每次读到了有效日期。Fox 日志里的 `persist.sys.timezone` 只作用于本地显示，不能据此替 macOS 加减八小时。 |
| FKI | Linux `drivers/fki/fki_main.c` 的 `fki_realtime` 用 `ktime_get_real_ts64`。仓内 [模块版](../source/xnulinux/fki-ko/fki_mod.c#L814) 也如此。计时器计数使用 CNTVCT，和 UTC 用途不同。 |
| XNU 初始化 | [调用 812](../source/xnulinux/xnu-ko/xnu_main.c#L573) 把 Linux 实时时钟传给 [PEGetUTCTimeOfDay](../source/xnulinux/xnu-patches/0002-linux64-host-devices.patch#L401)。配套 K27 的 `IOStartIOKit.cpp:90` 进入 `clock_initialize_calendar`，`osfmk/kern/clock.c:1052` 读取 UTC，与系统计时值建立日历基准。 |
| 唤醒 | `IOPMrootDomain.cpp:3240` 存在 `clock_wakeup_calendar` 调用。`clock.c:1268–1300,1378–1391` 区分单调时钟与 UTC 路径。UTC 落后于已推算的访客时间时，后一条分支可将睡眠增量记为零。实际 Linux 休眠能否触发此入口、选择哪个分支以及 macOS 用户态校时是否运行均待实测。 |
| 重新联网 | 当前 [恢复入口](../tools/boot-menu/yudi-recovery.sh) 和 [无线连接脚本](../tools/boot-menu/wifi/link.sh) 没有验证访客、宿主和独立时间源一致。网络连接成功本身不能说明两侧已经对时。 |

离线核对的 `kernel-k27.macho` 摘要为 `f9d26eb3445ab0731a8228fe2fc02f4ce820f75875e5581c1196ea361355691c`。其中 `_clock_initialize_calendar` 和 `_clock_wakeup_calendar` 的机器码都存在到 `_PEGetUTCTimeOfDay` 的调用。此次没有改配套或确认它在设备上的运行状态。

## 采集和判读

在首帧后、确认实际休眠并唤醒后、联网前后各取一组。锁屏动画静止不构成休眠证据。在同一个访客会话里给每组指定唯一标签，如 `cold`、`awake`、`linked`。重启后换文件。

用已有的串行命令通道依次在下面各端执行 `sh clock-sample.sh 角色 标签`。每次只取标准输出的一行，按顺序存进同一文本。脚本位于 [tools/boot-menu](../tools/boot-menu/clock-sample.sh)，可通过标准输入运行，例如 `sh -s -- guest cold < clock-sample.sh`。脚本没有内置设备传输、登录或分发功能。

| 顺序 | 执行位置 | 参数 |
|---|---|---|
| 1 | 已独立核准 UTC 的电脑，可选 | `reference cold` |
| 2 | OrangeFox shell，当前工作盘运行中 | `host cold` |
| 3 | 正在显示的 macOS 终端 | `guest cold` |
| 4 | 同一 OrangeFox 会话 | `host cold` |
| 5 | 同一台独立参考电脑，可选 | `reference cold` |

参考读数须成对出现，不能取自同一台平板的宿主或访客。没有可信参考就省略第 1、5 步。REC 端结合 `.recovery-result` 的 `monitor/presented`、引导 ID、启动器 PID 和进程起始时刻识别会话。访客端依靠调用方保证取自当前访客并实时串行执行，标签用于防止混组，不能证明消息来源。原记录带会话标识，留在本地即可。

```sh
python3 -B tools/boot-menu/clock-check.py samples.txt
```

[校验器](../tools/boot-menu/clock-check.py) 比较 Unix 秒数，用 `%z` 展示时区偏移，不对 UTC 做二次偏移。每次宿主取时前后读 `/proc/uptime`，对应 Linux `fs/proc/uptime.c:27` 的 BOOTTIME，包含挂起时长。结果用毫秒上下界表达秒级截断和命令时延。只有整个区间都在 ±2 秒容差之外才报偏差。这个阈值用于诊断，不代表精度保证。单次宿主读数超过 0.5 秒、组窗口超过约 5 秒或跨会话，均需丢弃该组。手工逐行切换终端可能太慢，优先使用已打开的命令通道。

| 退出码 | 含义 |
|---|---|
| 0 `consistent` | 每组均提供了独立参考，未检测到超限。 |
| 1 `attention` | 发现可信区间外的偏差、两组之间实时时钟相对 BOOTTIME 的跳变或时间倒退。正常校正也可能产生跳变，先看前后参考值。 |
| 2 `incomplete` | 记录缺失、格式异常、宿主组内不稳定或会话不一致。仅补取受影响的一组。 |
| 3 `relative-only` | 未见相对异常，至少一组缺少参考。不能排除双方一起偏时。 |

`guest-host-skew` 先排查访客初始化、睡眠和唤醒。`host-reference-skew` 与 `guest-reference-skew` 同时出现时先核对宿主校时。`guest-time-backwards` 提醒注意跨组保存文件的时间排序。若正在排查 HTTPS 失败或文件时间异常，还需分别确认实际连接结果和同一文件的修改时间。此工具没有访问任何网站或用户文件，也没有验证证书、文件写入或真实睡眠。

## 离线复现

```sh
python3 -B tests/test_fox_clock.py -v
```

七组用例用合成的 `date`、系统名、进程和 REC 回执驱动采样脚本，另覆盖八小时正常间隔、同源错误、访客停走、宿主跳时、时间倒退、跨会话及乱序。全部用例无需设备和网络。

## 从独立桌面一次采集

仅在已授权的独立桌面上使用。把本仓 `clock-sample.sh` 放在 REC 私有暂存目录，用本地文件计算 `SHA`，确认同一回执和工作盘。以下 `REMOTE_SAMPLE` 为设备端脚本的绝对路径，`TAG` 为未用过的 1 到 20 位字母数字串。不要同时操作串行控制台。

```sh
adb -s "$SERIAL" shell -T sh -s -- "$REMOTE_SAMPLE" "$SHA" "$TAG" \
  < tools/boot-menu/clock-pair.sh > samples.txt
python3 -IB tools/boot-menu/clock-check.py samples.txt
```

[配对脚本](../tools/boot-menu/clock-pair.sh)只发一条访客读时命令，取两次宿主时间之间的唯一回应。首次等待文件日志的 5.04 秒样本已拒绝。改读内核环后得到有效样本，无参考时返回 3（`relative-only`）。未验证睡眠唤醒、外部校时或联网。
