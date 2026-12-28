# 独立启动的 Wi-Fi 预扫描

[扫描器](../tools/boot-menu/wifi/approve/scan/offers.c)只为本机启动界面生成一次可供选择的开放网络列表。没有连接、写入配置、保存网络名或常驻服务的行为。用户选择与加入前的重新校验由授权流程负责。

## 接入条件

- 启动端先验证本机为已匹配的恢复环境、当前 `wlan0` 和同一 WPA 后端有效。程序无参数，只使用 [原扫描实现](../tools/boot-menu/wifi/scan.c)的 `/tmp/yudi-wifi/ctrl/wlan0`。要求有效用户为 root、状态目录属主和组均为 root 且权限 0700、控制目录和控制套接字属主为 root。检查路径上的对象类型，拒绝用符号链接替代这些对象。这些检查不能单独证明后端身份。
- 标准输出只接受启动者持有的私有管道或 FIFO。不要接终端、日志、调试跟踪或文件。父进程须边读边等待，读至 EOF 后核对退出状态，再使用完整名单。非零退出丢弃所有内容。成功可以是零行。
- 每行是小写 ASCII `bssid12 ssid_hex`，中间一个空格，末尾换行。地址没有冒号。SSID 为 1 至 32 个原始字节，十六进制表示。最多 128 行，最长 9,984 字节。按信号强度从高到低排列，同强度按 BSSID 二进制排序。不同地址允许同名，选择时必须同时使用地址和原始名称。

## 扫描与筛选

与 [wifi/build.sh](../tools/boot-menu/wifi/build.sh) 使用的 [WPA 2.10-21ubuntu0.4 固定输入](../tools/boot-menu/wifi/ubuntu-arm64.sha256)配套，参考其 `wpa_supplicant/ctrl_iface.c`、`bss.c` 和 `src/common/wpa_ctrl.h`。BSS 表会保留旧记录。程序在同一已连接的 Unix 数据报套接字上执行以下操作，共用 18 秒扫描时限。

1. `ATTACH` 后分页读取扫描前的 BSS ID 和更新代次。发出一次 `SCAN`，让 `yw_scan_step` 处理结果事件及原始信息元素。遇忙、超时、缺页或超出容量即失败，不自行再扫。
2. 只读查询当前 BSS 的地址、代次、年龄和标志。只保留比扫描前更新的最新一代、年龄不超过 10 秒且与原结果匹配的记录。只返回精确的 `[ESS]`，排除隐私位、IBSS、RSN、WAPI、RSNX、WPA、WPS、OWE 过渡信息、异常地址、无信号、空名称和全零名称。相同 BSSID 有多条记录时全部舍弃。
3. `DETACH` 及关闭套接字后再交付名单。后续加入仍要验证用户选择、接口身份、有效期和新的扫描结果。开放网络的身份和可信程度无法凭扫描确认。

## 离线构建和验证

使用 Linux、Python 3、GCC、ASan、UBSan、AArch64 GNU 工具链与静态 libc。构建脚本只接受新的输出路径。扫描器按同一编译单元复用 `scan.c`、`scan.h` 和 `scan-abi.h`，不另行链接重复对象。

```sh
python3 -B tests/test_fox_wifi_offers.py -v
bash tools/boot-menu/wifi/approve/scan/build.sh out/rec-wifi-offers/candidate/wifi-offers
```

[回放脚本](../tests/test_fox_wifi_offers.py)用[本地替身](../tests/fox_wifi_offers.c)接管身份、路径、绑定和连接，使用合成 Unix 套接字驱动真实主入口，日志只记录测试结果。`out/rec-wifi-offers/test.log` 记录五项测试，覆盖单次扫描、翻页、二进制名称、旧代、重复、空名单、128 行边界、溢出、忙碌、截断和私有输出检查。补充的 WPS 信息元素过滤见 `wps.log`。`paired/elf.log` 记录最终 GNU ARM64 静态 PIE，摘要前缀 `3715b59b`。无动态解释器或共享库依赖，未保留网络选择函数。未编译 Bionic 版本，未连接真实设备或无线后端。
