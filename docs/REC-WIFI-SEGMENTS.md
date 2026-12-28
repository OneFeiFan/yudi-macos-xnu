# 两段原生 Wi-Fi 扫描之间的选网

26B123 实验版。第五版已[通过私有地址设置](REC-WIFI-PRIVATE.md)。连接之前，系统第一次扫描读出一条结果，14 毫秒后又发起第二次请求，第二次没有读到条目。随后系统选网失败。没有捕获两次请求的完整筛选条件，无法仅凭顺序确定设备故障原因。

## 如何复现

[对照用例](../tests/test_rec_wifi_bsd_segments.cpp)用同一套上报代码生成两批结果。第一段请求 2.4 GHz 的信道 5，第二段请求 5 GHz 的信道 36。两批宿主记录都有同一个开放热点，第二批有新的更新号。第一段向系统发送一条，第二段不发送。第五版拒绝这个热点，第六版允许进入待确认阶段。用例中的两组信道是构造条件，不能由此认定实机也用了这两个信道。

[第六版](../tools/boot-menu/wifi/queue/segments/segments.inc)只在当前站点内保存相邻两批简表，内存上限 12 KiB。仍只向 WCL 发送本段查询要求的条目。若本段仅因信道不同而未上报，上一段实际上报的条目还须在本段完整扫描里重新找到，更新号必须前进且为最新值。两批都要求相同名称和唯一 BSSID，安全参数重新核对。不同名称、不同定向地址、受保护、重复、过期或消失的目标都不能靠上一批补回。第三批不能继承第二批未上报的条目。

只沿用较早的可见时间，30 秒上限不续期。确认、撤销、真实离网与本次授权仍使用原有工作循环、最新扫描代号、[桌面核对](REC-WIFI-UI.md)和[橙狐批准](REC-WIFI-MENU.md)。日志只记录数量、是否限制信道及 `current`、`split`、`missing`，不打印网络标识。`WCL_ASSOCIATE` 返回成功只代表驱动接受请求。

## 构建

使用[第五版](REC-WIFI-PRIVATE.md)的主仓环境、交叉工具链、设备专用输入和成套产物。在主仓用新的输出目录。以下命令不操作平板。

```sh
W=tools/boot-menu/wifi/queue/segments
P=out/rec-wifi-address-1434
B=out/rec-wifi-segments-1449
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_wifi_bsd_segments.py -v
python3 -B "$W/link.py" out/rec-accept-1228/installer \
  private/repro-1212/pair-clean/tools/kc-stock.unpack out/kc-source-1r38lndr \
  out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$P/linked/guest" "$B/linked"
python3 -IB "$W/package.py" out/rec-rebuild-1228/cache out/rec-home-1228/fox "$B/linked" "$B/candidate"
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_segments_transition.py "$P/candidate" "$B/candidate"
```

第六版 KC `8adfdacf`，橙狐 `bbb7551d`，运行包 `6eb415aa`，归档 `30e67663`。仅 `station-probe.o` 改动，宿主无线脚本、传输协议、图形栈和 Boot 沿用前版。维护时按[配套恢复顺序](REC-JOINT-HOME.md)同时保留第五版 `04212ce7`、`beae6190` 和原选择。

## 验证范围

离线分段扫描、拒绝错配、写入中断恢复和配套回退均通过。第六版随后已在实机启动。驱动记录过 `source=split` 和 `source=current`，两类结果都能进入关联请求。原生菜单尝试中出现约 10.24 秒后撤销的情况。未取得原生入网成功证据。后续配套、桌面确认器的限制和宿主代连结果见[联网实测](REC-WIFI-CONNECTION.md)。
