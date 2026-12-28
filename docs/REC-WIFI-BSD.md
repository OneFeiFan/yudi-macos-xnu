# 独立启动时保留首次 Wi-Fi 接口

2026 年 12 月 28 日 · 小米平板 6 Max · macOS 26B123 · 候选 `c16a96c6`

**已从 [6e4ab088](REC-JOINT-HOME.md) 更新至 `c16a96c6`。实机恢复了 en2，Wi-Fi 仍显示强制关闭。** 本页记录首次注册。联网、菜单搜索和切换热点各自需要实机证据。

## 现象和依据

橙狐的无线驱动扫描到 7 项。访客已启动 `configd` 和 `airportd`，IOKit 和 `networksetup` 列出 Wi-Fi 端口 `en2`，电源状态为 `Off (forced)`。此时 `ifconfig en2` 找不到接口，`en0` 只有内部地址。本次未指定热点，不能从外网超时判断热点连接失败。

- 宿主单调时钟从 3417.736 到 3427.565 秒。驱动每次约等 2 秒就释放端点和队列，4 次返回 `e00002d8`，其间 3 次重试返回 `e00002d5`。整轮约 9.83 秒便停止发布。
- 访客时钟中，启动时间为 10:12:08.029。约第 9 秒启动 `configd`，第 11 秒启动 `airportd`。首次观察到 `InterfaceNamer` 写入 `en2` 时间戳是 10:12:22.467，距启动约 14.44 秒。
- 两组记录的时钟基准不同。回放确认短等待会丢失晚到的命名机会。命名记录本身不能证明系统已交付可用接口。

[站点变更](../tools/boot-menu/wifi/queue/bsd/stage.py)沿用[上一版控制器](REC-WIFI-INIT.md)与原计时器。仅冷启动首次自动发布在成功绑定后最多保留 45 秒，一旦 BSD 接口就绪便结束等待。首秒每 20 毫秒检查，随后每 250 毫秒检查。显式连接和后续注册仍用 2 秒。断电、设备身份变化或停止时照常释放，不借用 `en0`。

## 在干净源码中回放

在仓库根目录用 Linux、Python 3 和带 ASan、UBSan 的 Clang 运行。无需平板或系统盘。

```sh
python3 -IB tests/test_rec_wifi_bsd.py -v
```

旧路径在接口晚到时丢失 4 次绑定。候选在模拟第 14.7 秒拿到接口，绑定 1 次。另覆盖立即成功、并发扫描、45 秒到期、无线关闭、身份变化和停止清理。

## 维护者离线配套

下列路径沿用本次开发机的前序构建布局。需要已校验的本机 26B123 输入、前版 KC 和收据、橙狐构建树、已链接的菜单、私有离线缓存及原有交叉工具链。链接审计使用 Capstone 5.0.9，配套演练使用 bubblewrap。公开源码不含这些本机产物或系统盘。换设备或版本时应重新审查输入与摘要。

```sh
set -eu
B=out/rec-wifi-bsd-replay
W=tools/boot-menu/wifi/queue/bsd
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
export YUDI_JOINT_FOX="$HOME/projects/yudi-orangefox/orangefox_16"
export YUDI_JOINT_OBJECTS="$PWD/out/fox-image-1227/candidate/objects"
export YUDI_FILES_SSL_DEV="$PWD/out/rec-wifi-address/station/deps/libssl-dev_3.0.13-0ubuntu3.18_arm64.deb"
python3 -B "$W/link.py" out/rec-accept-1228/installer \
  private/repro-1212/pair-clean/tools/kc-stock.unpack out/kc-source-1r38lndr \
  out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  out/rec-wifi-init-1228/linked/guest "$B/linked"
python3 -IB "$W/package.py" out/rec-rebuild-1228/cache out/rec-home-1228/fox "$B/linked" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_pair.py "$B/candidate"
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_service.py "$B/candidate"
```

只有 `station-probe.o` 变化。KC 前缀 `98ab5934`，运行包归档 `22dc13de`，启动器 `c16a96c6`，橙狐 `0a98bb05`。完整摘要见新生成的 `linked/desktop.lock.json`、`candidate/build.json` 及各目录校验文件。橙狐 ramdisk 仅启动脚本变更，它固定了允许加载的 KC 摘要。Boot、菜单、触控、显示和工作盘保持原配套。

两项配套测试仅操作隔离目录及普通文件。已确认错配被拒绝、配套切换和退回成功、模拟首块写入中断后恢复原文件且启动选择未变。保留旧橙狐 `01e9da6a` 与 `6e4ab088` 运行包成对恢复。不得混用两代维护脚本。

## 本次实机结果

A 槽回读一致，重启后 7 个恢复环境组件及 KC 匹配，保留旧选择。普通菜单启动后进入 macOS 桌面，首个绑定等待约 13 秒后成功，注册返回 0。`ifconfig` 中 `en2` 已为 `UP,RUNNING`。系统服务已启用，打开无线电源的请求却返回服务不可用，复查仍为 `Off (forced)`。后续检查发现[接口被当作有线](REC-WIFI-MEDIA.md)。当前结论仅覆盖首次绑定。未连接任何热点。

旧版退出时，访客已经正常关机，橙狐仍等待一个正在读取已消失进程命令行的 `tr` 子进程。单独结束该读操作后，橙狐正常返回。此项待单独处理。

## 实机验收要点

1. 核对本次橙狐、启动选择和实际 KC 摘要。从普通独立启动菜单进入桌面。
2. 在本次内核日志找 `YudiWifi: first BSD attached after` 或 `YudiWifi: first BSD retired`。后者保留到期、是否见到 BSD、身份及无线状态，先按原因处理。
3. 以 `networksetup -listallhardwareports` 返回的 Wi-Fi 设备名为准。用 `ifconfig` 确认接口确实存在，检查 `networksetup -getairportpower` 及原生菜单扫描。接口名称可能变化。
4. 只对指定的测试热点确认关联、租约、路由、DNS、HTTPS 和切换。区分宿主可联网、访客数据通路可用及访客原生控制可用。
