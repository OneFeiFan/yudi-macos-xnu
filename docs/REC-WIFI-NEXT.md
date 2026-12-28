# 原生 Wi-Fi 菜单与本次扫描

本候选已离线链接和打包，未安装。沿用[已开启站点的原生包](REC-WIFI-QUEUE.md#真实配套启动包)作为对照与整套恢复输入。不要把单独的 `kc.bin` 覆盖到已配对的包中。

## 本次修复

1. 旧站点只要宿主扫描非空，就可能把这次扫描用于桌面确认。回放中两个同名热点 A 和 B 都在宿主结果中，macOS 请求只看 B。旧站点向 WCL 提交 B 后，收到缓存的 A 请求仍弹出确认。另行确认 A 后确实向共享槽提交了 JOIN。测试中的宿主拒绝由夹具注入，不能据此认定设备曾经误连。
2. 第一次 BSD 接口绑定失败后，站点会安排 250 ms 重试。旧版本只要收到 JOIN 就取消重试，即使没有任何合格扫描。回放中旧版只绑定一次，之后接口仍缺失。新版本等到合格请求成功发布前台确认票才取消首次重试，无效请求不会中断注册。显式取消、离网与关停仍按原处理。

[投影](../tools/boot-menu/wifi/queue/next/stage.py)直接叠在上一版上，沿用同一工作循环、共享槽、前台票和橙狐预授权。只改变站点对象，不另开服务。

- [候选表](../tools/boot-menu/wifi/queue/next/menu.inc)放在原来用 `IOMallocZero` 分配的会话对象中，定长 4996 字节，最多 128 条。只为可以发出 `YW_RESULT` 的合规开放热点保留名字。每行的 BSSID 用来拒绝重复地址，即使另一行被筛掉。数据不写入日志、磁盘或新增注册项。
- 生成器从锁定的[站点授权逻辑](../tools/boot-menu/wifi/approve/producer/permit.inc)提取开放网络判定，要求更新序号非零。频道、SSID、BSSID、IE 格式仍由实际 [WCL 解析器](../tools/boot-menu/wifi/wcl-scan.h) 检查。确认票只对本次扫描中唯一的目标出现，原有 30 秒扫描时限、15 秒确认时限、精确原始字节匹配和站点身份检查不变。开始下一次扫描、扫描失败、显式离网、提交 JOIN 或停止会清理候选表。没有定时清理线程，超时后即使表仍在内存也无法申请新票。
- 在 A 上浏览时仍允许显示扫描结果。切到 B 仍需[事先分别批准](REC-WIFI-SWITCH.md)、主动离开 A、等待释放、重新扫描和单独确认 B。只支持一次请求指明一个开放接入点。保留被动扫描、多候选和加密网络的原有限制。

## 离线复现

WSL 主仓执行，旧版对照与新版各自只运行一次。需要可用的 C11、C++17、ASan、UBSan。后半段链接沿用 [26B123 配套输入](REC-WIFI-QUEUE.md#复现)、LLVM、Capstone 和既有 `out/rec-wifi-assoc/guest`。链接输出路径必须尚不存在。

```bash
set -eu
t=$(mktemp -d "$PWD/out/rec-wifi-next.XXXXXX")
export TMPDIR="$t"
YUDI_NEXT_BEFORE=1 python3 -IB tests/test_fox_wifi_next.py
python3 -IB tests/test_fox_wifi_next.py
nice -n 15 python3 -B tools/boot-menu/wifi/queue/next/link.py \
  out/rec-accept-1228/installer private/repro-1212/pair-clean/tools/kc-stock.unpack \
  out/kc-source-1r38lndr out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$t/guest"
```

[回放](../tests/test_fox_wifi_next.py)复用真实 C++ 站点、WCL 请求入口、桌面确认接收器与共享槽。IOKit 父控制器、时间、无线硬件、服务状态和租约回执使用夹具，热点、地址和请求均为合成值。已验证首次注册恢复、无可见结果、地址及频道筛选、SSID 变化、重复 BSSID、IE 错误、保护标记、无更新号、128 条结果、旧票失效、A 离开后新扫描切 B 及两次归还以太网。没有访问无线设备。

本地证据位于 `out/rec-wifi-next-1228/`。`before.log` 与 `current.log` 是前后回放，`link.log` 是实际链接记录。[链接器](../tools/boot-menu/wifi/queue/next/link.py)按当前 26B123 核对 WCL 扫描及加入槽 614、615 和请求布局。8 个自定义驱动、97 个预链接记录，5 个网络对象中只有 `station-probe.o` 变化。保留原来的工作队列、故障报告器、日志流、已开启电源响应、电池及输入检查。原 SDK 第 16 槽差异仍在。

| 本轮文件 | SHA-256 |
| --- | --- |
| `guest/kc.bin` | `2ee97748d8a84378edb7e9dca4ccf3012b1883bc6309c09d62729bfb7d284f07` |
| `guest/menu.json` | `3a3231d8fd22417e48b1dee0fd88350c0b54a4d817559121a99db30e50399a61` |

## 独立安装与恢复配套

[打包入口](../tools/boot-menu/wifi/queue/next/kit.py)读取 `out/rec-wifi-on-kit/final/` 的安装器和镜像，以及 `out/rec-wifi-assoc/overlay/projection`。保留上版完整配套的识别，增加 `desktop-menu-v1` 与 `two-open-menu-v1`。派生启动脚本只替换上一版 KC 摘要。复用[上版的固定镜像工具、原始恢复镜像和本机私有输入](REC-WIFI-QUEUE.md#真实配套启动包)及公开实验测试键，仍检查 AVB 和解包内容。没有重编 KC、OrangeFox 或其他驱动。原构建工具输出的 `YUDI_WIFI_ON_IMAGE_OK` 是继承的步骤名，实际版本看 `build.json`。

在主仓根执行。已经有上述 `guest/` 时直接复用。输出必须在 `out/rec-wifi-next-1228/` 下且不存在。此过程读取已验证的本机工作盘配置，所有私有产物请留在本机。本机运行包与盘的身份绑定，不能复制到另一台设备。

```bash
set -eu
umask 077
o=out/rec-wifi-next-1228
p="$o/fresh"
nice -n 19 python3 -IB tools/boot-menu/wifi/queue/next/kit.py "$o/guest" "$p"
nice -n 19 python3 -IB tests/test_fox_wifi_next_kit.py "$p"
```

本轮实际输出在 `out/rec-wifi-next-1228/final/`，日志在同级 `kit.log`。

| 文件 | SHA-256 |
| --- | --- |
| `image/recovery.img` | `97753597f0ca1010e805dc1d91f4c1e87b06f5f2ac5c35d517e8528c05dec4f6` |
| `installer/SHA256SUMS` | `113a5bbaab7249170fee70b695f70d4bf32bca486fdc1138ae1c936640ee2dc3` |
| `prepared/kit-d4e051bead037cba.tar.gz` | `e64347f297b5ca49390a4a1ddf35971683d4773a0c8482b8587e69540d8bffd3` |

[实包验收](../tests/test_fox_wifi_next_kit.py)先调用新安装器的 `rec-local.py --check-pair` 对应函数，再复用[现有增量更新与恢复测试](../tests/test_fox_input_pair.py)。回放更换期望的两份菜单锁和文件差异，保留真实的安装、选择与恢复脚本，在临时目录模拟 REC 属性、路径、权限和硬件预检。仅限本机可信产物。

`out/rec-wifi-next-1228/pair.json` 记录此次验收。

- 两个完整组合均通过，交叉组合在安装器和选择脚本中均被拒绝。18 项 ramdisk 检查中仅 `system/bin/yudi-recovery.sh` 变化。80 项运行文件中 76 项复用，只替换 `firmware/kc.bin`、`boot-probe.sh`、`REC-INPUT.json` 与 `REC-INPUT.sha256`。原生 Wi-Fi 启用参数只有一次，保留 8 核、同一份 `xnu.ko`、授权、WPA、桌面确认器和图形组件。
- 增量归档 18,606,685 字节，全量 86,250,311 字节。离线验证忙碌、陈旧确认、缺少启动脚本与新旧错配均拒绝。切换发布前和恢复发布后各模拟一次中断，重试后回到原选择，旧包未被覆盖。增量只用于回放，临时产物已清理。
- 恢复前必须保存当时实际使用的镜像和运行包。此次回放以前一版 `f9120ebd` 镜像和 `45359a8b` 运行包为起点。选用新包时需要 `97753597` 镜像。恢复旧选择之前要先回到旧镜像，目标相符才允许恢复。单独切换 KC 或用新镜像恢复旧包都会被拒绝。这里验证的是本地回放，没有变更平板的选择、镜像或磁盘。

实机仍需确认父控制器能否启动、BSD 注册、系统菜单是否实际显示和发出对应请求，以及双确认后的 DHCP、DNS、应用联网与正常离网。提交 `postMessage` 不能证明系统界面一定接收或展示结果。
