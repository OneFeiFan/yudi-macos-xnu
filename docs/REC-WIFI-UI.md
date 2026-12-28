# 在桌面预先打开 Wi-Fi 确认器

独立启动的可选实验。需要[支持桌面确认的访客驱动](REC-DESKTOP-WIFI.md)和已有的[橙狐单次批准](REC-WIFI-MENU.md)。本轮只调整前台应用，保留原有驱动和授权。应用未在设备上运行。

## 怎样选网

1. 在橙狐批准一个开放接入点，记下它的地址。进入桌面后打开 **确认 Wi-Fi 请求**。如需定位权限，先在这里请求。CoreWLAN 用该权限读取名称和地址，工具不查询坐标。
2. 保持准备窗口打开，去系统 Wi-Fi 菜单选择已批准的网络。回到窗口点 **检查本次请求**。若先从系统菜单选网再打开工具，会直接核对仍然有效的请求。
3. 在列表中对照地址和名称，点 **核对地址**。有同名接入点时按完整地址区分。无法核实、没有主动选网或临时改变主意时，点 **取消本次请求**。
4. 最后核对一次，点 **确认一次**。是否已连接请看系统 Wi-Fi 菜单。需要再次检查时，使用同一窗口，上一笔的选择不会带入新请求。

**确认时间从驱动收到请求开始，最长 15 秒。** 打开工具、休眠或再次检查都不会续期。系统也可能更早终止请求。接受确认只会继续当前站点操作，能否联网取决于原有授权与宿主应答。应用无法判定某笔系统请求是否源自手动点击。

## 遇到提示时

| 情况 | 操作 |
| --- | --- |
| 尚无请求 | 让准备窗口留在桌面，手动选网后再回来检查 |
| 未获定位权限 | 在系统设置的“隐私与安全性 → 定位服务”中检查权限，然后重新选择 |
| 缓存为空、缺地址或没有开放接入点 | 等待系统 Wi-Fi 菜单显示附近网络。工具不会主动扫描或猜测地址 |
| 接口缺失或重复 | 检查实验访客版本与系统 Wi-Fi 接口。本工具不会挑选任意接口继续 |
| 超时、目标变化或原请求已撤销 | 回到系统菜单重新选择，旧确认不能用于新请求 |
| 已经连上，想换网 | 先在系统中手动断开。若要更换橙狐批准的目标，需返回橙狐重新批准。工具不会主动断网 |
| 核对中切换应用、休眠或切换用户 | 本次核对终止。重新选网后打开工具 |

准备窗口没有绑定待决票据，不计时轮询，也不会在后台批准新请求。关闭准备窗口不影响其他请求。进入核对后会检查焦点、定位权限、票据和连续时间。即使临近超时，提交前也会再次核对接口和缓存中的接入点。取消只发送给原票据，无法代替后台任意请求做决定。

## 离线构建与验收

从主仓根目录执行。使用与原确认器相同的 MacOSX26.1 SDK 和 LLVM 21。输出路径需位于 `out/` 下且尚不存在。

```sh
python3 -B tests/test_fox_wifi_ui.py
python3 -B tools/boot-menu/wifi/desktop/ui/build.py \
  "$DVM_TREE/toolchains/sdks/MacOSX26.1.sdk" out/rec-wifi-ui/final
```

[独立构建器](../tools/boot-menu/wifi/desktop/ui/build.py)先核对四份原始输入摘要，再复用原应用里的 IOKit 收发、缓存解析、网络标签和启动入口。更新的[准备及核对窗口](../tools/boot-menu/wifi/desktop/ui/review.inc)与[判定函数](../tools/boot-menu/wifi/desktop/ui/session.h)只进入新应用。输入或 ABI 变化时需先复核。应用与原确认器使用相同的捆绑标识，属于替代构建，不应同时使用。保留上一版及其回执以便恢复。

- `build.json` 记录应用、编译参数和投影源摘要。`ui.json` 记录原始输入、新增输入和投影结果。`imports.txt` 记录框架导入。
- [合成回放](../tests/test_fox_wifi_ui.c)在 ASan、UBSan 下运行真实判定函数，涵盖无请求、权限缺失、接口数量、已连接、连续时钟边界、中文同名 AP、缓存变化、取消、失焦及票据替换。应用另行交叉编译为 arm64 Mach-O。
- 尚未实测 AppKit 弹窗、焦点、授权、系统缓存、驱动收件及真实联网。回放无法证明目标系统允许在 15 秒内完成操作。没有安装应用、改动默认包或重建访客 KC。

## 与电源及手写笔的联合配套

以下供开发者离线装配。此选项增加一次桌面确认，适合核实系统请求和用户选择。普通版继续使用开机前的一次授权。此实验仍限制为本次批准的一个开放接入点，没有提供在桌面随意切换其他热点的能力。

先完成[电量联合装配](REC-POWER-WAKE.md#与无线笔和键盘一同装配)，沿用那一批 `INSTALLER`、`PEN`、`ROUTE_KC`、`POWER`、`IMAGE` 等变量。使用本版安装器，另选全新的输出目录。在主仓根目录执行。

```bash
set -eu
d=tools/boot-menu/wifi/desktop
work="$PWD/out/desktop-confirm"
mkdir "$work"
python3 -B "$d/paired.py" "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
    "$PEN" "$ROUTE_KC" "$POWER" "$work/network"
python3 -B "$d/ui/build.py" "$DVM_TREE/toolchains/sdks/MacOSX26.1.sdk" "$work/ui"
python3 -IB "$INSTALLER/prepare.py" --rec-state "$STATE" --firmware "$FIRMWARE" \
    --output "$work/prepared" --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$IMAGE" "$PEN" "$SCAN" \
    --rec-wlan "$ROUTE_KC" --rec-files --rec-power "$POWER" \
    --rec-desktop-wifi "$work/network" "$work/ui"
python3 -IB "$INSTALLER/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$work/prepared"
```

**以上普通包装配需要另备应用。** 若尚未取得确认器，可先按[离线领取版](REC-DESKTOP-FETCH.md)制作含应用的橙狐，并确认 `bundled_wifi_client=true`。 检查输出含 `desktop=desktop-power-v1`、`power=power-wifi15-v1`、`wifi=route-v2`。装配只核对 `ui/YudiWiFiConfirm.app`、应用构建记录及配套 KC，不往工作盘安装应用。先在原系统中按现有的本地应用交付流程确认应用能启动、取得所需权限，再考虑切换实验包。未能打开应用时，保持原包，否则请求会超时。启用后需要恢复时，保留同一橙狐，切回此次实验之前的电源版启动包。

离线参考在 `52bf4299` 镜像上从 `be9279fc` 切到 `0db119a0`。访客集合 `398c887f` 和前台应用 `c6549978` 成对，锁定输入见 [paired.lock.json](../tools/boot-menu/wifi/desktop/paired.lock.json)。五个网络对象只改了 `station-probe.o`，保留原网络传输、输入和 273 个电源虚函数槽。79 项运行文件复用 76 项，只有 KC、启动核对及配套记录不同。增量为 18,605,860 字节，已演练中断、拒绝过期选择及回退。用 [Pair.test_local_update](../tests/test_fox_input_pair.py) 复核时设置 `YUDI_REC_CHANGE=desktop`，其余变量与同镜像电量更新相同。实机仍需确认前后台切换、定位权限、系统菜单等待、实际联网及断开恢复。
