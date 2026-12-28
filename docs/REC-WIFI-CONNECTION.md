# 橙狐独立桌面与 Wi-Fi 实测

2026 年 12 月 28 日，yudi，macOS 27.2。**系统菜单可以搜索热点，原生入网没有通过。** 本页记录开发环境的配套版本。公开仓库提供源码与重建方法，不分发系统盘、SDK、系统内核集、固件、用户配置或调试日志。

## 当前能做到什么

| 路径 | 实机结果 | 仍未验证 |
| --- | --- | --- |
| 橙狐启动独立桌面 | 显示桥上报共享帧，访客出现新版内核标记，约 19 秒后登记无线 BSD 接口 | 本版正常关机、系统更新 |
| macOS 原生 Wi-Fi `en2` | 能扫描和发出关联请求。第六版观察到约 10.24 秒后 `WCL_JOIN_ABORT`。新版确认器受定位授权影响，最后 `en2` 未关联 | 从系统菜单连接、离开再换网 |
| 宿主代连，访客走 `en0` | 单独实验中高通无线驱动关联开放热点。修复租约后，访客指定 `en0` 和不指定网卡访问 `https://example.com/` 均为 HTTP 200，后者收到页面标题 | 重启后的自动生效、Safari 画面验收 |

接受 WCL 请求与成功关联分开记录。没有证据表明每次取消都由定位授权引起。宿主代连的结果不能用于判断菜单连接成功。开放热点仅用于测试，不宜传输敏感内容。

## 实装配套

[橙狐设备树与独立启动补丁](https://github.com/OneFeiFan/device_xiaomi_yudi/tree/8128b3673b7e993a94ce106b0fc2599ecc3f7f77/macos) · [FKI 实机内核与构建工具](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1) · [版本选择](KERNEL.md#独立启动源码对照)。设备树清单记录的 `2fdb9dd0` 与 `fc0dfd53` 的 `source/` 完全一致，后一提交附带原版导出工具和说明。

| 组件 | SHA-256 |
| --- | --- |
| A 槽 Boot | `691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2` |
| A 槽 recovery | `47e839093de659b9e2403761fc5ac9b20f38c9493be103ea71863107d83fa98b` |
| 启动器 | `4aa986db86fa422711417ebc6773cf9d731171efdeca30f05012843c96211be7` |
| 运行归档 | `2f5071e7c859b9c6b03af8bc187fffe02c2464bb9a256c2b6e494152ed52ea3f` |
| 访客 kernel | `8fbdb8f517b82ed1033ee8ef61bcd4b0239fdefb6c5ff318738cd53c6c68f4e6` |
| 访客 KC | `f66dd4f5953d8d8bacc438e83b7e60c04e1f05a6e482c09d4d09d31477410f5d` |
| 独立部署的确认器，签名前可执行文件 | `5ec2821cf35a42eec81980aa062f95db055e209ffad3f4a47aff659a1d83c532` |
| 临时租约脚本 | `d85da204da7d8acb6be6791c1887cd08a16ec6760e7be01700aaea934225ee8e` |

沿用 [Android 内核](KERNEL.md)，本次未改 Boot。与[分段扫描版](REC-WIFI-SEGMENTS.md)相比，运行包中只有 KC 及配套索引和启动校验发生变化，橙狐中只改动 `yudi-recovery.sh`。上表最后两项独立于配套归档，不能指望安装默认 Actions 套件或重启后自动得到这两项。

## 源码包内的离线检查

使用 Linux、Python 3、GNU patch、GCC/G++、ASan 和 UBSan，在仓库根目录运行。网络、时钟、桌面点击与设备状态均使用测试输入。

~~~sh
W=tools/boot-menu/wifi
B=out/rec-wifi-connect-1449
mkdir -p "$B/tmp"
export TMPDIR="$PWD/$B/tmp"
python3 -IB tests/test_rec_wifi_portable.py
python3 -B tests/test_rec_wifi_connection.py
python3 -IB "$W/lease/portable.py" > "$B/lease.sh"
sha256sum "$B/lease.sh"
~~~

[端到端回放](../tests/test_rec_wifi_connection.py)连接实际访客站点逻辑和宿主处理逻辑，覆盖延迟撤销、分段扫描、目标不匹配、A 离网后重新扫描 B、迟到应答和归还 `en0`。默认使用合成帧。使用[配套网络构建](REC-WIFI-RETURN-PATH.md)的 ARM64 依赖和 QEMU，可加上真实 DHCP 帧回放。将以下两个路径改为本机对应位置。

~~~sh
python3 -B tests/test_fox_wifi_dhcp.py out/rec-offline-1228/round1/station \
  out/fox-install-1227/deps/usr/bin/qemu-aarch64-static --frames "$B/frames"
YUDI_ROUTE_FRAMES="$PWD/$B/frames" python3 -B tests/test_rec_wifi_connection.py
~~~

橙狐的 shell 无法用带符号的 32 位比较可靠地检查 DHCP 无符号上限。实测 3599 秒的合法租约在配置地址之前就被拒绝。BusyBox 的 `ip -o` 还可能在地址标签后紧接反斜线和 `valid_lft`，原检查因此拒绝写路由。[生成器](../tools/boot-menu/wifi/lease/portable.py)校验旧脚本摘要后重建临时脚本，改用现有 awk 计算到期时间，仍严格核对地址归属。实测使用原管理流程的 `reserve`、本次租约标识与接口，BusyBox `udhcpc` 的参数为 `-B -f -i wlan0 -n -t 3 -T 3 -p "$state/dhcp.pid" -s "$hook"`。其中 `-B` 请求广播应答。未对其他接口做路由清理。受保护网络、真实换网及自动续租跨租期仍未验收。

## 开发环境的配套重建

先完成[独立桌面合装](REC-JOINT-HOME.md)和[第六版](REC-WIFI-SEGMENTS.md)的输入准备。需要同版本 XNU 源码和对象、已授权的本机 KC、SDK、网络头文件、笔和电源配套、已构建的橙狐输入及安装器缓存。路径约定见 [guest.py](../tools/boot-menu/cpu-core/halt/trace/guest.py) 与 [replay.py](../tools/boot-menu/cpu-core/halt/replay.py)。仓库提供每项自有改动，专用输入由本机准备。安装器中的 `scripts/fileset_kc.py` 由 [Actions 打包脚本](../.github/scripts/pack-kernel.py)从固定的上游输入收集。对应的实物配套检查需预先生成该安装器，公开源码检查不会把缺少配套的测试标为通过。以下命令不会刷机，需使用新的输出路径。

~~~sh
M=tools/boot-menu
D=out/rec-wifi-segments-1449
K27_SOURCE="$PWD/out/ports-20261212/kc/out/k27/xnu" python3 -IB tests/test_rec_preboot.py
python3 -B "$M/cpu-core/preboot.py" "$B/preboot"
python3 -B "$M/cpu-core/preboot-kit.py" "$B/preboot" "$D/linked" "$B/candidate"
python3 -IB "$M/cpu-core/preboot-transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_preboot_transition.py "$D/candidate" "$B/candidate"
~~~

[Preboot 补丁](../source/xnulinux/xnu-patches/preboot/0032-linux64-system-preboot.patch)只在成功挂载相应角色后设置系统卷标志。离线验证覆盖成功、失败、Recovery 和重复应用。运行期间卸载 Preboot 的权限要求可能变化。没有进行关机修复验收。开发重建先核对[固定的 35 个输入](../tools/boot-menu/cpu-core/halt/trace/source-inputs.json)，不要求本机曾经创建某棵临时 Git 树。

[桌面确认器](../tools/boot-menu/wifi/desktop/quick/build.py)是可选实验，受系统定位授权和请求时限约束。使用 LLVM 21 和对应 SDK 运行 `python3 -IB "$W/desktop/quick/build.py" out/kc-source-1r38lndr/toolchains/sdks/MacOSX26.1.sdk "$B/app"`。在测试访客上可用 `sudo sh install.sh BUILD_DIR` 执行同目录的[安装脚本](../tools/boot-menu/wifi/desktop/quick/install.sh)，脚本拒绝覆盖旧应用。定位失败时停止本次操作。

维护时先保留原选择、原工作盘、A 槽镜像与匹配的运行包。按[配套切换顺序](REC-JOINT-HOME.md#从-e7f4e3b6-更新与恢复)恢复同一组组件。此次离线演练覆盖错配拒绝、中断恢复和回退，前一组为 `bbb7551d / 6eb415aa / 8adfdacf`。原生 Wi-Fi 联网、关机与默认升级均不能以本页的离线结果替代实机验收。

## 设计参考

[AirportItlwm 的站点处理](https://github.com/OpenIntelWireless/itlwm/blob/53c51c2cdd6e4b69beb91f310d74c53422b0f8bd/AirportItlwm/AirportSTAIOCTL.cpp#L1025-L1087)和[一加平板的 WLAN 接口](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/4c19514fc7847b5dd0d81e6828c0347e28923fb3/drivers/soc/wifi/Sm8750Wifi/WifiApple80211.h#L1159-L1187)用于核对操作返回值与实际状态的区别。[一加的 AirLink](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/4c19514fc7847b5dd0d81e6828c0347e28923fb3/drivers/soc/wifi/Sm8750AirLink/Sm8750AirLinkInfra.cpp#L38-L46)用于比较以太网路径。此处沿用 yudi 现有站点、队列和高通驱动。

## 按阶段取回源码

以下提交按本次归档顺序排列。版本可取回不代表其中每个功能都已通过实机验收。重建当前配套请使用本页所在提交，早期检查点依赖对应的本地开发输入。表中最后一笔之后的租约生成器和源码包检查修正也在本页所在版本。

| 阶段 | 提交 |
| --- | --- |
| 独立桌面集成，输入、文件、音频、电源及联网 | [`6d495ebfd`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/6d495ebfddaa0321057f338c2cd96dd764f65384) |
| 八核、启动限制与内存计量 | [`5524cd950`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/5524cd95087676ba32bc4ce4b1836d780ce34a11) |
| FKI 分段内存收尾 | [`14effc627`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/14effc627d827cba006935f616fca5710ccf54eb) |
| 分配时序与小内存观测 | [`0e39c4abd`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/0e39c4abd06c89c82a14398d9e7bb7c24f4f30a4) |
| 紧凑桌面和可用内存 | [`e1e748852`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/e1e748852c67fc8d1c786e8328a80d140635cdeb) |
| 内存适配与配套检查 | [`568633d88`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/568633d88e922ac877f73ee41ccdc2a42ca6d518) |
| 宿主内存与独立桌面合装 | [`877fb1adf`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/877fb1adf63bd0f68e25320ae18ef560daa10bb1) |
| 独立桌面、文件交接与恢复 | [`50e80d46d`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/50e80d46d914a78b54cd0a57d533ffac0ce5e392) |
| 无线 BSD 接口 | [`f99a78457`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/f99a78457b9a0f7966d4e54721b472d729951607) |
| 无线介质 | [`6b68a8edd`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/6b68a8edd56257b3a954d5837af0661e91fec4f0) |
| 无线能力和初始状态 | [`66df7d25f`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/66df7d25f6afd2055b355f21f2114eb70920cc7a) |
| 信道与私有地址 | [`b170c7bb8`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/b170c7bb8c0c459f4cbb89f90cff4e3cdbf08017) |
| 分段扫描 | [`272c75da7`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/272c75da7aa20746417caa8602092fb367edd824) |
| Preboot、配套恢复和无线回放 | [`6d16f8e49`](https://github.com/OneFeiFan/yudi-macos-xnu/commit/6d16f8e495dfb28a36a9aacc37064c8ae1e1ded2) |
