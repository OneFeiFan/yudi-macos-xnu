# 独立启动模式下的 Wi-Fi 地址

适用于小米平板 6 Max 和 macOS 26B123。以[第四版的实测](REC-WIFI-CHANNELS.md)为起点。第五版改动针对连接开放热点时，系统设置私有地址返回 `0xe00002c7` 的问题。

## 两个接口

- **macOS 的 en2** 使用系统下发的首个地址。单链路驱动接受本机初始地址或本地管理的单播地址。站点在现有工作循环里更新收发筛选、当前注册记录和下次注册的地址。硬件地址查询与宿主身份保持独立。已有连接、待确认关联、尚未结束的离网操作或待发送数据都阻止中途换址。再次设置当前地址不拆连接。
- **橙狐的 wlan0** 在高通驱动首次装载后、启动 supplicant 和选择热点之前尝试设置随机本地地址，读取接口实际值确认成功。只操作这次恢复环境新创建的未启动接口。没有改写持久化地址、校准数据、固件或 Android 设置。已启动的接口和已选网络不会被改动。
- 两个接口通过原来的三层转发通信。物理地址按橙狐无线驱动冷启动更换，同一次启动期间多个热点可能看到同一物理地址。尚未实现按热点单独轮换无线地址。若驱动不接受随机地址，保留发现功能。虚拟接口选择私有地址且宿主仍是全局地址时，桌面确认不能提交连接。判断以设备报告为准，不能据此断言接入点实际看到了哪个地址。

## 构建和回退

使用同一主仓的[前序机型输入](REC-WIFI-BSD.md)和[第四版输出](REC-WIFI-CHANNELS.md)。第四版安装包、A 槽恢复镜像和启动选择要一起保留。所有命令从主仓执行，输出目录必须是新目录。

```sh
W=tools/boot-menu/wifi/queue/address
P=out/rec-wifi-channels-2225
B=out/rec-wifi-address-1434
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_wifi_bsd_address.py -v
python3 -B "$W/link.py" out/rec-accept-1228/installer \
  private/repro-1212/pair-clean/tools/kc-stock.unpack out/kc-source-1r38lndr \
  out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$P/linked/guest" "$B/linked"
python3 -IB "$W/package.py" out/rec-rebuild-1228/cache out/rec-home-1228/fox "$B/linked" "$B/candidate"
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_address_transition.py "$P/candidate" "$B/candidate"
```

[站点改动](../tools/boot-menu/wifi/queue/address/station.inc)仅改变 `station-probe.o`。宿主沿用既有网络模块和 supplicant，只向[新配套的启动脚本](../tools/boot-menu/wifi/queue/address/privacy.sh)加入一次冷启动配置。KC `61eb1de1`、橙狐 `04212ce7`、启动器 `beae6190` 和归档 `9b5bc94b` 属于同一配套。不要混刷。

本机测试覆盖地址设置、还原、已关联时拒绝变更、无效输入、失效站点、地址写入失败及读回不一致。用离线目录验证了匹配升级、拒绝错配、回退和中途写入失败的恢复。未使用可写原盘。

## 现场检查

按[选择热点](REC-WIFI-MENU.md)和[桌面确认](REC-WIFI-UI.md)区分“系统接受地址”“系统发起关联”“宿主实际联网”三个步骤。普通独立启动可以定位前两个环节，不能据此验收连接。只用指定的测试网络。日志记录状态和错误码，不能公开热点、地址、磁盘和确认票。

## 第五版实机结果

A 槽镜像写回核对成功。启动后核对七个橙狐文件、当前选择及实际 KC。普通入口启动到 macOS 桌面，18 秒后首次注册成功，宿主记录 `YUDI_WIFI_REC_PRIVATE_READY`，`wlan0` 读回本地管理地址。`en2` 收到私有地址，系统两次 `SET_MAC_ADDRESS` 均返回 0。

在本机指定的开放热点上执行 `networksetup -setairportnetwork en2 "$TEST_SSID"`。系统依次发起两次扫描，第一次读取到一条结果，第二次只见结束码。两次设置地址后紧接的 `WCL_ASSOCIATE` 都返回 `0xe00002d8`，没有观察到待确认请求。宿主保持未关联。该次启动未从橙狐预选热点，没有验证确认器、实际接入、取址或切换。下一步见[分段扫描](REC-WIFI-SEGMENTS.md)。

切换到第五版之前，第四版正常停止请求在数据卷卸载后发生 `initproc exited`，宿主停止钩子之后橙狐进程收到信号 11，回执停在 `stop/running`。保存了故障记录与单独的故障盘副本，重新进入橙狐后才安装。故障副本仅用于分析。该次关机失败，后续启动成功不改变关机结论。
