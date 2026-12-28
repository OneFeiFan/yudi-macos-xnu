# macOS 原生 Wi-Fi 的控制器初始化

2026 年 12 月 28 日 · 小米平板 6 Max · 26B123

**实机 `a0c26a4b` 已识别无线网卡并显示电源开启。** 系统支持信道和扫描缓存仍为空，详见[信道与工作模式](REC-WIFI-CHANNELS.md)。

## [上一版 f64088b9](REC-WIFI-MEDIA.md) 的实机定位

- 橙狐 `40b22255` 与访客 KC `c9876311` 进入桌面。宿主报告无线驱动、射频及控制已就绪，DHCP 等待关联。12 秒后首次 BSD 注册成功。
- `airportd` 的 `_getIfListCopy` 返回 0 并报告 1 张无线网卡，紧接着记录 `Found AirPort interface en2` 和 `BSD driver init failed for en2`。介质查询正常，Wi-Fi 服务已启用，电源仍为 `Off (forced)`，CoreWLAN 未返回默认接口。此处依据系统接口与日志，未验证图形菜单点击。
- 同一份记录中，卡能力请求 74 次返回 `0xe00002c7`，驱动版本请求 37 次成功。旧控制器的能力查询直接返回“不支持”。两类请求都带有 `isDriverAvailable=0`，仅看此字段无法解释差异。未证明能力查询是唯一阻塞点。

## 本地复现

按[首次接口注册](REC-WIFI-BSD.md)准备设备专用输入、编译工具和环境变量，保留[无线介质版](REC-WIFI-MEDIA.md)的真实链接目录与配套。以下命令在主仓运行，输出目录需为空。设备镜像、工作盘和日志仅在本地保留。

```sh
W=tools/boot-menu/wifi/queue/card
B=out/rec-wifi-card-1292
P=out/rec-wifi-media-1328
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_wifi_bsd_card.py -v
python3 -B "$W/link.py" out/rec-accept-1228/installer \
  private/repro-1212/pair-clean/tools/kc-stock.unpack out/kc-source-1r38lndr \
  out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$P/linked/guest" "$B/linked"
python3 -IB "$W/package.py" out/rec-rebuild-1228/cache out/rec-home-1228/fox "$B/linked" "$B/candidate"
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_card_transition.py "$P/candidate" "$B/candidate"
```

本版检查 26B123 的请求号、记录长度和位图位置。控制器在 28 字节记录内写入版本 1、23 字节位图和清零的尾部填充。只声明站点已经发送的扫描完成事件，不虚报加密、关联或电源能力。仅 `controller-probe.o` 变化。ASan 和 UBSan 用例覆盖注册期间、有效与无效接口、空指针、失效控制器和缓冲区边界。

新 KC `590cf5c5`、橙狐 `7e005733`、运行包 `a0c26a4b`、归档 `14ef924a` 必须配套。隔离演练检查真实归档、拒绝交叉配对、升级、回退和中断恢复。前一版 `f64088b9` 保留作回退。

## 实装结果

A 槽回读一致，重启后核对了 7 个橙狐文件、启动选择和访客 KC。独立启动进入桌面。11 秒后完成首次 BSD 注册，取样的 44 次卡能力查询全部返回成功。`airportd` 把 `en2` 加入无线设备列表。`networksetup` 返回 `On`，CoreWLAN 默认接口为 `en2`，电源和服务均开启。`isDriverAvailable=0` 和日志初始化警告仍存在。这些记录无法单独判定控制器初始化失败。系统扫描请求及限制见[下次验收](REC-WIFI-CHANNELS.md)。
