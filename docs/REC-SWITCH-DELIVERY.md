# 在一次启动中依次使用两个开放热点

适用于有两台已获准测试的开放热点、换网时可以主动断开的用户。本地已生成并核对整套候选，普通安装包仍默认使用单选。**尚未验证真实无线电、macOS 菜单和断网恢复。** 只需要一台热点时，继续用[单选版](REC-DESKTOP-FETCH.md)。

首次使用先[领取桌面确认器](REC-DESKTOP-FETCH.md)。按[双选菜单说明](REC-WIFI-SWITCH-MENU.md)在橙狐分别核对 A 和 B 的名称和地址，在 macOS 确认 A。要换网，主动离开 A，等旧地址和租约释放后重新扫描，确认 B。同名热点要核对完整 BSSID。系统不会在断线后自动加入另一台热点。未支持带密码网络。

**选择版本**　第一行是待实机验收的修复候选。下面两行保留给离线对照，旧内核不能配新启动脚本。每行都要同时使用该行恢复镜像、访客内核与宿主站点。表中为本地示例摘要前八位，准备后的运行包标识与本机状态有关。构建工具核对完整摘要。

| 双选配套 | 恢复镜像 | 访客内核 | WPA 站点 | 说明 |
| --- | --- | --- | --- | --- |
| 无线接口修复候选 | `917d5ad6` | `65cd6ba2` | `68a9f549` | 等磁盘可读，再匹配无线驱动。完整校验 arm64e 接口 |
| 重新扫描版 | `3252fcf4` | `c977fef3` | `68a9f549` | 实机遇到启动等待和创建无线队列时的内核异常 |
| 早期双选版 | `fbcf7bdd` | `398c887f` | `ff5faa7f` | 留作回退，断开后可能显示无效的 B 提示 |

[访客改动](REC-WIFI-SWITCH-GUEST.md)清除离网前的扫描资格。[宿主改动](REC-WIFI-SWITCH-DRAIN.md)只在旧配置未清理完时暂缓当前请求，通常无需等待。扫描临时繁忙时最多再试两次，共享原来的 18 秒时限，连接命令不会自动重发。若确认取消或时限用完，请重新检查菜单，必要时在橙狐重新授权。

## 启动时序与接口检查

用当前源码构建 [REC 宿主模块](REC-JOINT-INPUT.md)。在系统盘首次成功读取至少一个 512 字节块前，宿主让原有的接收线程稍后再试。盘头探测、写入和读取失败都不会触发匹配。新模块默认保留 `XnuEthernet`，只有校验通过的新版配套才会带 `rec_wifi_native=1`。

原先用占位名称声明继承的方法，链接地址能对上，arm64e 的方法标识却不同。实际故障发生在 `IO80211Controller::createWorkLoop` 调用 `createWorkQueue` 时。新构建让 Clang 按声明方法的原始类和签名生成接口。[核对工具](../tools/boot-menu/wifi/family/audit.py)逐项比较同一内核集合内控制器的 471 项和无线接口的 684 项，发现差异即停止打包。原版系统内核、签名策略和信任缓存不变。

## 装配

在主仓根目录执行。先按[桌面确认器装配](REC-DESKTOP-FETCH.md)准备同版 `INSTALLER`、`STATION`、`CLIENT`（UI 输出）和 `NETWORK`（桌面网络内核目录）。可提前运行该文的 `paired.py` 生成 `NETWORK`。沿用[橙狐菜单构建](REC-WIFI-MENU.md)的基础 `KIT`、`FOX16`、`ORIGINAL_BUILD` 和[电源、唤醒及输入](REC-POWER-WAKE.md)的其他输入。`MENU` 指带首次领取的原单选组合菜单目录，含 `gui` 和 `partitions.hpp`。完整工具链和前置构建见[双选菜单复现](REC-WIFI-SWITCH-MENU.md)。输出必须用主仓下的新目录。

先生成上表第一行所需的两端输入。下面 `NETWORK` 先指向旧桌面版（`398c887f`），只用来核对来源。新工具直接识别配套的 `switch.kc` 和 `switch.json`，不必改名、覆盖旧盘或重新编译整个橙狐。需要 Capstone、AArch64 交叉编译器，以及与这套安装包匹配的 SDK 和 WPA 构建目录。

```bash
set -eu
M=tools/boot-menu
B="$PWD/out/my-switch"
mkdir -m 700 "$B"
D="$M/wifi/switch"
nice -n 15 python3 -B "$D/guest/link.py" "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
  "$PEN" "$ROUTE_KC" "$POWER" "$NETWORK" "$CLIENT" "$B/control"
nice -n 15 python3 -B "$M/wifi/family/link.py" "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
  "$PEN" "$ROUTE_KC" "$POWER" "$B/control" "$CLIENT" "$B/guest"
python3 -IB "$M/wifi/family/audit.py" "$INSTALLER/kernel" "$B/guest/kc.bin"
nice -n 15 python3 -IB "$D/drain/build.py" "$STATION" "$B/station"
NETWORK="$B/guest"
RADIO="$B/station/wpa_supplicant"
```

`control` 只用来对照。修复候选使用 `guest/kc.bin` 和 `guest/family.json`，配套菜单的图形程序与 XML 不变。如已有同版链接输出，设置 `NEXT` 指向已核验的链接目录，下面会在重封时核对源文件、补丁与程序。否则脚本会生成该目录。

```bash
SWITCH="$B/projection"
python3 -IB "$M/wifi/switch/menu/stage.py" "$MENU" "$M/yudi-recovery.sh" \
  "$NETWORK" "$CLIENT" "$INSTALLER/rec-files/Yudi-Exchange.zip" "$RADIO" "$SWITCH"
if [ -z "${NEXT:-}" ]; then
  NEXT="$B/link"
  YUDI_REC_SWITCH_DIR="$SWITCH" YUDI_REC_FILES=1 YUDI_REC_APPROVE=1 \
  YUDI_REC_JOINT_MENU=1 YUDI_REC_ONBOARD=1 bash "$M/relink-mtp.sh" \
  "$FOX16" "$ORIGINAL_BUILD" "$NEXT" --history "$KIT"
fi
YUDI_REC_SWITCH_DIR="$SWITCH" YUDI_REC_WAKE_INPUT=1 YUDI_REC_ONBOARD=1 \
  YUDI_REC_JOINT_MENU=1 YUDI_REC_APPROVE=1 YUDI_REC_FILES=1 YUDI_REC_KIT="$INSTALLER" \
  YUDI_REC_ACCESSIBILITY=1 YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 \
  bash "$M/repack-panel.sh" "$FOX16" "$ORIGINAL_BUILD" "$B/image" --history "$NEXT"
cp -a "$INSTALLER" "$B/installer"
python3 -IB "$B/installer/prepare.py" --rec-tune --rec-state "$STATE" --firmware "$FIRMWARE" \
  --output "$B/prepared" --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$B/image" "$PEN" "$SCAN" \
  --rec-wlan "$ROUTE_KC" --rec-files --rec-power "$POWER" --rec-switch "$SWITCH" \
  --rec-desktop-wifi "$NETWORK" "$CLIENT"
python3 -IB "$B/installer/rec/tools/boot-menu/rec-local.py" --check-pair "$B/image" "$B/prepared"
```

完整配对应显示 `YUDI_REC_PAIR_OK`、`desktop-family-v1` 和 `two-open`。两个构建步骤与准备步骤要引用同一份投影。缺失、过期或混用会停止装配。若链接环境导致摘要变化，先核对编译输入和差异，保留原配套。桌面端与菜单端分别使用[内核配套](../tools/boot-menu/wifi/desktop/family.lock.json)和[双端配套](../tools/boot-menu/wifi/switch/menu/family.lock.json)核对新版，未变化的项目沿用[旧版菜单](../tools/boot-menu/wifi/switch/menu/release.lock.json)。如果出现 `Inconsistent first-fetch input`，说明首次领取记录与安装目录不一致。请从[单选基包重新生成完整安装目录](REC-DESKTOP-FETCH.md)，不要只复制校验工具或重新计算外层摘要。保留旧镜像、旧安装目录与运行包，恢复时三者一同选回。不要发布含本机状态的输出目录。

## 离线验收

用完整安装包回放菜单和热点切换，验证新旧版本混用会被拒绝。

```bash
YUDI_SWITCH_LINK="$NEXT" YUDI_SWITCH_PACKAGE="$B" YUDI_SWITCH_SOURCE="$SWITCH" \
  python3 -IB tests/test_fox_switch_delivery.py -v
```

以下是历史升级用例，仅适用于早期双选包 `OLD` 和重新扫描版 `B`，不能作为修复候选的升级结论。

```bash
YUDI_REC_COMBINED="$B" YUDI_REC_PREVIOUS="$OLD/prepared" \
  YUDI_REC_PREVIOUS_INSTALLER="$OLD/installer" YUDI_REC_PREVIOUS_IMAGE="$OLD/image" \
  YUDI_REC_CHANGE=rescan python3 -IB tests/test_fox_input_pair.py Pair.test_local_update
```

此前从旧双选升级到重新扫描版，恢复镜像校验表中只改了 `system/bin/yudi-recovery.sh`。图形程序仍为 `f33f9861`。运行包复用 74/79 项，更新内核、站点、启动核对脚本和两份配对记录。增量 19,006,413 字节，未计入恢复镜像。新旧交叉混装被拒，中断后恢复及选回旧版通过。若要复现更早的单选到双选升级，用旧双选作 `B`、首取桌面单选作 `OLD`，并设置 `YUDI_REC_CHANGE=switch`。

回放从整包读取确认器 ZIP、菜单、启动脚本、站点和内核，再用相同链接输入和实际站点事件循环执行同名热点交接。注入两次旧配置删除失败后，B 只打开一次扫描。射频、操作系统接口和租约用模拟数据。实机还需确认滑动目标、A 取得地址与可用网络、离网和新扫描的先后顺序、B 独立确认后能重新联网，以及失败时能返回单选。
