# macOS 的定位

**驱动侧已核对并补强，尚未在平板上得到位置。** 平板没有 GPS，设备树里关闭了基带。macOS 和 Mac 一样用 Wi-Fi 定位：系统的 `locationd` 扫描周围热点，向苹果查询它们的位置。这里不伪造坐标，也不替换系统服务。

## 需要什么

| 条件 | 状态 |
| --- | --- |
| 热点地址、信道和信号强度正确 | 已对照 26B123 的 `IO80211BSSBeacon::setBeaconDataFromMsg`。扫描时间由系统在收到时填写，不会过期 |
| 联网时仍能扫描 | 虚拟机中连续三次取得全部热点，连接不断 |
| 热点很多时不丢结果 | 原来超过 128 个就整次作废，Wi-Fi 菜单也会变空。现在保留信号最强的 128 个 |
| 状态刷新的瞬间扫描不失败 | 与连接一样短暂重试 |
| 能访问苹果定位服务器 | 取决于网络。公开资料显示这项查询不需要设备凭据，未在本机验证 |

## 使用

更新 [Wi-Fi 三个部件](REC-WIFI-NATIVE.md)后联网，在“系统设置 → 隐私与安全性 → 定位服务”中打开，再打开“地图”点定位箭头。周围热点越多越准。手机热点、新装的路由器和带 `_nomap` 的网络通常没有收录。

没有蓝点时，在 macOS 终端运行：

```bash
curl -fsS http://192.168.77.5/location | sh
```

它依次检查扫描、联网、定位开关和一次实际定位，指出卡在哪一步，结果存到桌面的 `yudi-location.txt`。坐标、热点名称和地址会被遮掉。没有更新 `xnu-net` 时，直接把 [maclocation.sh](../tools/boot-menu/rec-tools/host/maclocation.sh) 拷进 macOS 用 `sh` 运行。

## 离线验证

```bash
python3 -IB tests/test_rec_wifi_native_scan.py
python3 -IB tests/test_rec_wifi_native_driver.py
sudo YUDI_WIFI_ONLY=test_8b_survey_while_online python3 -IB tests/test_rec_wifi_native.py
(cd tools/boot-menu/rec-tools/host && go test -run Location .)
```

检查脚本只用替身命令测试过，未在 macOS 上运行。
