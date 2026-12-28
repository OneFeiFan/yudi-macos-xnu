# macOS 原生 Wi-Fi 的控制器初始化

2026 年 12 月 28 日 · 小米平板 6 Max · 26B123

**实机的无线接口已经出现，但还不能用系统菜单联网。** 当前实装 [f64088b9](REC-WIFI-MEDIA.md)。下一版 `a0c26a4b` 只在电脑验证过，不能据此判断联网已修复。

## 实机定位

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

## 下一次实机只检查变化的边界

先核对载入版本与能力查询的返回值。能力查询返回成功后，检查 `airportd` 能否完成初始化、CoreWLAN 能否取得默认接口、系统菜单能否开启并显示实际扫描结果。如果初始化仍失败，记录紧接着的第一条失败请求及驱动可用状态。不能单凭电源命令返回 0 判成功。关联和切换只对指定的测试网络验收，分别检查地址、路由、DNS 和 HTTPS。
