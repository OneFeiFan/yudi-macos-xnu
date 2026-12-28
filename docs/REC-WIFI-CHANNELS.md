# 原生 Wi-Fi 工作模式与扫描信道

2026 年 12 月 28 日 · 小米平板 6 Max · 26B123

**运行包 `0df7ab83` 已在实机的系统设置中显示附近网络。尝试连接指定的开放热点时，设置无线地址失败，尚未联网。**

## 上一版 [a0c26a4b](REC-WIFI-CARD.md) 的对照

| 检查 | 实机结果 |
|---|---|
| 高通驱动与橙狐 | 支持 26 个不同信道。一次扫描返回 6 条 2.4 GHz 记录和 1 条 5 GHz 记录，没有关联热点。 |
| macOS | 控制器能力查询成功。`en2` 已启用，电源与服务为真，CoreWLAN 工作模式为 0。 |
| 原生查询 | `OP_MODE` 和 `SUPPORTED_CHANNELS` 分别有 36 和 72 次返回 `0xe00002c7`。 |
| CoreWLAN | 宿主扫描前后，支持信道数和缓存条目数均为 0。宿主扫描不会自动向访客发布结果。 |

系统设置提交的扫描子请求出现 `err=0`，未证实实际交付了无线记录。调试期间一次脚本的 `osascript` 进程退出，另一次请求触发 XPC 参数解码错误且未得到结果集。不能把这两次调用当成空列表。下列只读对照直接取 CoreWLAN 的属性，不主动发起扫描、不输出热点名称。

```sh
networksetup -getairportpower en2
osascript -l JavaScript -e '
ObjC.import("CoreWLAN")
var i = $.CWWiFiClient.sharedWiFiClient.interface
var n = function(v) { return v == null || v.isNil() ? -1 : v.count };
[ObjC.unwrap(i.interfaceName), i.powerOn, i.serviceActive, i.interfaceMode,
  n(i.supportedWLANChannels), n(i.cachedScanResults)].join(",")
'
```

## 变更与限制

[站点查询](../tools/boot-menu/wifi/queue/channels/station.inc)补上基础设施站点模式和支持信道列表。根据实机 `wpa_cli get_capability channels` 选择 1–13、36、40、44、48、149、153、157、161 和 165。参考 [PianoWifi](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/main/drivers/soc/wifi/PianoWifi/WifiApple80211.h) 的站点表示，实际字段大小与调用位置按本机 KC 核对。未启用 DFS、6 GHz、其他带宽或无线接入点模式。扫描和地区控制仍由高通驱动与宿主 supplicant 执行，表本身不授权发射。

这是一台开发机的保守配置。更换地区、设备或固件后必须重新核对可用信道。调用方指定额外筛选条件时返回不支持，避免返回错误的地区信息。若本机真实请求使用此类条件，需要据实补齐对应处理。全长 4,824 字节，前 8 字节为版本和计数，400 个 12 字节条目后保留 16 字节筛选区。在调用方缓冲区中填写，内核栈不另建整份记录。

## 本地复现

沿用[首次注册的工具链与环境变量](REC-WIFI-BSD.md)和[控制器版的真实产物](REC-WIFI-CARD.md)。设备专用输入、系统盘和固件不包含在源码导出中。以全新的输出目录执行以下命令。

```sh
W=tools/boot-menu/wifi/queue/channels
B=out/rec-wifi-channels-2225
P=out/rec-wifi-card-1292
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_wifi_bsd_channels.py -v
python3 -B "$W/link.py" out/rec-accept-1228/installer \
  private/repro-1212/pair-clean/tools/kc-stock.unpack out/kc-source-1r38lndr \
  out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$P/linked/guest" "$B/linked"
python3 -IB "$W/package.py" out/rec-rebuild-1228/cache out/rec-home-1228/fox "$B/linked" "$B/candidate"
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_channels_transition.py "$P/candidate" "$B/candidate"
```

仅 `station-probe.o` 变化。实物配套为 KC `e53478e2`、橙狐 `a0623c06`、归档 `b76d012c` 与启动器 `0df7ab83`。ASan 与 UBSan 检查了工作模式、22 个信道、边界、筛选字段、失效站点和空指针。隔离演练已验证拒绝错配、升级、恢复与中断回退。

## 第四版实机结果

橙狐 A 槽 `a0623c06`、运行包 `0df7ab83`、访客 KC `e53478e2`。上一版请求关机后正常卸载 Data，内核记录 `guest halted, run ended`，橙狐收到 `returned`。仅说明本次正常，前两次[停机异常](REC-HOST-RELEASE.md)仍保留。

1. 从橙狐普通独立启动入口进入桌面。无线控制就绪，首次 BSD 注册耗时 12 秒。`networksetup` 显示 `en2` 已开启。运行上面的 CoreWLAN 查询，首次得到 `en2,true,true,1,22,0`。
2. 在桌面打开系统设置的 Wi-Fi 页，未由宿主另发扫描。约 36 秒后取样为 `en2,true,true,1,22,9`。同时宿主扫描缓存中 2.4 GHz 有 7 条，5 GHz 有 2 条。后续缓存更新到 10 条。共享画面中可以看到多个网络及信号、加密图标。缓存记录数不等于界面行数，未逐项匹配地址。
3. 在缓存中确认指定的开放热点唯一后，用 `networksetup -setairportnetwork en2 "$TEST_SSID"` 请求连接。一次命令触发两次关联，`airportd` 记录使用私有地址。两次内部 `SET_MAC_ADDRESS` 都返回 `0xe00002c7`，分别在 144 和 78 微秒后看到外部 `ASSOCIATE` 返回相同错误。没有观察到 `WCL_ASSOCIATE` 到达站点，宿主未关联。命令行测试不代表已实测点选菜单栏。
4. [站点声明](../tools/boot-menu/wifi/controller-abi.py)的 `setMacAddress(mloAddrArray&)` 直接返回不支持。配套 KC 的地址管理器有访问第 483 槽的路径。现有日志能定位到地址设置请求，尚不能直接证明内部选了哪条分支。下一步核对私有地址在站点、宿主和数据接口间的生效与恢复，不能在地址未生效时报告成功。

本次普通入口未预先选择网络。要验收实际连接，应配好[单次选择](REC-WIFI-MENU.md)和[桌面确认器](REC-WIFI-UI.md)。本次未验证授权交接、取址、DNS、HTTPS 或双热点切换。设备截图与网络明细仅留本机。
