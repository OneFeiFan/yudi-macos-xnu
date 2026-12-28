# 切换热点时检查实际的 REC 上行

本候选在[上版原生菜单](REC-WIFI-NEXT.md)基础上只更新恢复端的 WPA 站点。已做离线构建与故障回放，尚未部署。它核对的是 REC 到访客网络的本地条件，不能证明 macOS 的网络服务已注册、已获得 DHCP 地址或能访问互联网。

## 两处可复现的断点

旧版 `68a9f549` 的[租约监督](../tools/boot-menu/wifi/lease/supervisor.inc)检查关联、子进程、租约票号和期限。即使默认网关、上行 IP、DNS 文件或 `xnu0` 状态已经不对，旧票仍可能让 JOIN 共享槽收到 `YW_READY`。相反，[续租钩子](../tools/boot-menu/wifi/lease/hook.sh)持有 `lease.lock`，在更换地址时短暂移除 `lease.ready`。若工作循环正好在此时读取，旧站点会直接请求终止有效连接。两种情况都用合成数据复现，未推断其在平板上的发生率。

[新读者](../tools/boot-menu/wifi/return-path/path.inc)沿用原有的 500 毫秒工作循环和票据。它在提交 JOIN 成功及连接期间核对以下项目。

- 按现有 `lease.record` 和 `lease` 核对同一加入序号、地址、掩码、网关、解析地址。私有 `resolv.conf` 的属主、权限、内容和设备号、inode 必须吻合。拒绝替换成内容相同的新文件。
- 检查 `guest.sh` 的排他锁与 `xnu0` 的 UP 标志。通过只读 ioctl 按 `wlan0:y` 和票号末八位组成的标签取得本次 IPv4 地址和掩码。Linux 5.10 的 `net/ipv4/devinet.c` 中 `devinet_ioctl` 按此标签查找地址。
- 检查 `/proc/net/route` 中主表唯一的默认路由必须使用 `wlan0`、同一网关、度量 23771，且可用。按当前 5.10 源码 `net/ipv4/fib_trie.c` 的 `fib_route_seq_start` 和 `fib_route_seq_show` 解析。最多处理 256 行，缺项或格式不符拒绝认定就绪。没有枚举策略路由，也未发送网络探测。
- 对写锁只做非阻塞尝试。持锁时不产生新的成功回执，最多等到从首次遇忙起第二个整秒或已知租约截止时间，取较早者。原先的关联超时、主动离网和接口失效检查仍然有效。失效时沿用原有的 pidfd 和归属核验清理，不删除他人的网络配置，不代替用户选择另一个热点。

[投影及重链接](../tools/boot-menu/wifi/return-path/stage.py)核对原 [Wi-Fi 切换站点](REC-WIFI-SWITCH-DRAIN.md) 的输入及摘要，八项输入仅 `supervisor.inc` 变化。直接重新编译 WPA 入口并链接。无新增进程、无线命令、共享通道或外部探测。动态库依赖集合不变，新增的 `feof` 与 `ferror` 在同包 libc 中均有 GLIBC_2.17 导出。

## 离线复现

主仓根执行。回放需要 C11、ASan、UBSan 和 Python 3。交叉链接使用上版的 `out/rec-wifi-address/station` 编译输入及 `out/rec-switch-drain/station`。打包还需[已校验的本机安装状态、工具及上一套恢复输入](REC-WIFI-NEXT.md#独立安装与恢复配套)。若已保留当前站点二进制和回执，直接将 `"$d/station"` 指向现有产物并跳过交叉链接。打包输出必须选择新目录。私有安装与回放文件应只保留在本机。

```bash
set -eu
umask 077
w=tools/boot-menu/wifi/return-path
o=out/rec-wifi-path-1228
mkdir -p "$o"
d=$(mktemp -d "$PWD/$o/replay.XXXXXX")
export TMPDIR="$d"
nice -n 19 python3 -IB tests/test_fox_wifi_return_path.py
nice -n 19 python3 -IB "$w/stage.py" out/rec-wifi-address/station \
  out/rec-switch-drain/station "$d/station"
nice -n 19 python3 -IB "$w/kit.py" "$d/station" "$d/final"
nice -n 19 python3 -IB tests/test_fox_wifi_return_path_kit.py "$d/final"
```

[故障回放](../tests/test_fox_wifi_return_path.py)使用真实钩子脚本、文件锁和[站点回执代码与共享槽](../tests/test_fox_wifi_return_path.c)。地址、路由表、网卡、WPA 状态、设备读写和时间均使用夹具。候选拒绝 16 种无效加入，在延后回执时重新核对路径。已加入后丢失网关、DNS、接口或所有权，过期和写锁持续占用，均按既有路径撤销一次。正常续租时让真实 shell 写入过程停在撤下旧地址后，再提交新 IP 和 DNS，没有重复 JOIN 或意外断开。

## 与原生菜单配对

[打包工具](../tools/boot-menu/wifi/return-path/kit.py)核验 `out/rec-wifi-next-1228/final/`，沿用其 `2ee97748` KC 与 `desktop-menu-v1` 回执。新旧两套使用相同 KC，因此按完整 `switch.json` 选择，拒绝仅凭 KC 消除歧义。新恢复镜像只在原启动脚本中等长替换 WPA 摘要。保留原来的双目标确认、启用原生无线的参数、八核、模块、显示与电源路径。下表是本机 `out/rec-wifi-path-1228/` 中的实际文件。

| 路径 | SHA-256 |
| --- | --- |
| `station/wpa_supplicant` | `4a497859eeb30613cb4802de53a762a98d0be2dabfbe9a66d181731fafc6cd9c` |
| `station/station.json` | `f1f24fac7f91b5003d5f604ea09799bb0bed0645af25d99f84f4d83117aa919a` |
| `final/image/recovery.img` | `775702c1a6fe515b9218c1412547070eae644f3fcae216edc8156ca8bf09a221` |
| `final/installer/SHA256SUMS` | `ad6af06700c60a70d87f5b7ab0bfcdc496371f65451e98765a99cc0cab11e9a6` |
| `final/prepared/kit-5d068dac8b58e30f.tar.gz` | `dcdcb24392adb6eb843bacfefcc258a4d928c336db2cd973609aba2814cdcf5f` |

[配对与恢复回放](../tests/test_fox_wifi_return_path_kit.py)复用实际校验器和[安装与回退夹具](../tests/test_fox_input_pair.py)。两份完整配套通过，旧镜像配新运行包和反向组合均拒绝，准备阶段也拒绝两种错误投影。单换旧 WPA 或只按 KC 选择也无法通过。80 项中复用 77 项，仅 `rec-wifi/wpa_supplicant`、`REC-INPUT.json` 和 `REC-INPUT.sha256` 改变。离线增量为 411,336 字节，全量 86,251,601 字节。本次实际使用增量做暂存和恢复回放，已清理临时文件。

- 切换时用 `775702c1` 镜像配 `5d068dac` 运行包。回放模拟旧选择 `d4e051be`，恢复前先换回 `97753597` 镜像。忙碌、过期确认和双向错配被拒绝。切换生效前和恢复发布后模拟中断，重试后回到最初选择。以上对应本机原生候选实验，不能据此推测实机当前选择。
- `build.log`、`abi.json`、`replay.log`、`kit.log`、`final/build.json`、`pair.json` 分别记录站点构建、动态依赖、租约回放、打包、镜像和配套结果。临时环境模拟硬件、权限与挂载，未触碰实机。
- 实机需确认该 REC 可读 `/proc/net/route`、地址标签与 ioctl 行为、工作循环开销及续租时序。若权限或格式不符，此候选会拒绝报成功。连接后还应单独确认原生菜单、wlan0 租约、访客两端 DHCP、默认路由、实际 DNS 解析和应用流量，以及休眠唤醒、离开 A 后新扫 B 和断线恢复。只读检查存在采样间隙，不能防止两次观察之间发生变化，也不能自动修复第三方改写的路由。
