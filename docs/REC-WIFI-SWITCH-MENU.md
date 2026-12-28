# 在橙狐依次批准两个 Wi-Fi

以下为早期菜单的操作和单独构建说明。含离网修复的[新版配套](REC-SWITCH-DELIVERY.md)已完成离线回放，尚未装机。菜单在原有单选和首次领取入口旁增加了 **macOS · 依次批准两个 Wi-Fi**。只有本地操作才可以进入。请勿把菜单单独放入旧镜像，或用普通无线包承接这一入口。

## 操作

1. 在恢复环境解锁数据分区后，打开重启菜单，选择双热点入口。扫描前会核对本次运行的桌面确认版内核、无线站点和包含确认器的首次领取 ZIP。只有一个可用开放接入点时，请返回改用单选。
2. 在列表中核对 A 的名称和完整 BSSID，滑动确认 A。此时没有授权文件，也不会启动。先前选中的名称和地址保留在屏幕上。
3. 必须手动翻页，再选择 B。网络同名时请逐组比较地址。重复滑动 A 不会选择 B。B 的信息和确认提示完整显示后，再次滑动才会申请启动。
4. 两次选择需在同一批扫描的 60 秒期限内完成。返回、遮罩、灭屏、录屏、远程操作、运行版本或站点变化都会导致取消。授权总期限仍从第一次滑动起算 300 秒。超时不会延长。
5. 在 macOS 使用[桌面确认器](REC-WIFI-UI.md)确认 A。换网时先主动断开 A，等旧配置和租约释放，再重新扫描并单独确认 B。掉线或续租失败不会自动加入 B。详见[站点规则](REC-WIFI-SWITCH.md)。

选择两台热点不等于自动切换。应用的首次领取仍使用独立的只读入口。请提前取得可正常加载的确认器。镜像中存在 ZIP 只能证明可供领取，不能证明用户已经安装。双目标操作不会同时批准文件传输。

## 复现离线候选

在主仓根目录执行。使用 LLVM、C++17、ASan、UBSan、已有轻量 WPA 交叉构建输入，以及原橙狐的已生成 Soong 编译参数。所有输出放到新的 `out/` 目录。下面变量演示本轮使用的本机输入布局，二进制和构建缓存不属于公开源码。

```sh
D=tools/boot-menu/wifi/switch/menu
O=out/rec-switch-menu
MENU=out/rec-shift-1228/link/menu
RUNNER=out/rec-startday-1228/image/kit/device/xiaomi/yudi/recovery/root/system/bin/yudi-recovery.sh
NETWORK=out/rec-desklife-1228/network
CLIENT=out/rec-desklife-1228/ui
EXCHANGE=out/rec-readydesk-1228/Yudi-Exchange.zip
STATION=out/rec-wifi-address/station
FOX=out/fox-image-1227/candidate

python3 -B "$D/stage.py" "$MENU" "$RUNNER" "$NETWORK" "$CLIENT" \
  "$EXCHANGE" "$STATION" "$O/final"
nice -n15 python3 -B "$D/compile.py" "$FOX" "$O/final" "$O/arm64.json"
python3 -B tests/test_fox_wifi_switch_menu.py "$O/final" "$NETWORK"
```

- [生成器](../tools/boot-menu/wifi/switch/menu/stage.py)在 FILE-9、单热点、组合页和首次领取页已经合并的菜单上生成差异。它核对原菜单输入摘要，音频实验版或其他变体需另行核对。传入 WPA 构建目录时只增量编译站点。也接受同摘要的已重建站点文件。两种方式均核对最终 ELF 摘要。
- `menu.patch` 相对橙狐恢复目录生成。可在新的匹配临时目录内用 `patch -p1 --fuzz=0 --forward -i /绝对路径/menu.patch` 重放。也可直接取输出的 `gui/` 源码。补丁只覆盖菜单，不包含启动脚本、无线站点、确认器或访客 KC。
- `switch.json` 记录输入、投影文件和三个运行时核对值。生成器复用配套 `desktop_pair()` 核对应用和真实 KC，并通过 `finder(client)` 逐字节比较交付的 ZIP。使用新文件内容生成的 ZIP 时必须重新投影。构建结果不复用常规入口的已验收标签。
- `system/bin/yudi-recovery.sh` 新增只读 `switch-check` 和受约束的 `switch-run`。后者在原有版本锁内核对当前发布目录中的 `firmware/kc.bin`、`rec-wifi/wpa_supplicant` 以及恢复镜像的 `system/bin/yudi-files/Yudi-Exchange.zip`，并要求本次 YWA2 记录存在。普通 run 不能承接双选记录。文件内容、时钟、持锁进程和身份仍由站点校验。
- [定向编译](../tools/boot-menu/wifi/switch/menu/compile.py)在现有文件系统上以 Clang VFS 映射投影源码，使用原机型编译参数，去掉 ThinLTO 并只编译四个 C++ 对象，执行 ARM64 部分链接。没有安装或运行完整橙狐。

## 证据和交付限制

定向回放在原有菜单处理函数上执行，使用合成站点与页面输入，覆盖取消、漏绘制、同名热点、重复滑动、前台保护、超时、撤销、单选和普通启动。菜单进程写入的真实授权文件及独占锁交给第二个进程消费，继续运行此前的 A 到 B 站点回放。另在临时目录中执行生成的启动核对片段，拒绝错误 KC、旧站点、缺失 ZIP、缺票及普通启动误用双票。已核对普通首次领取 ZIP 不能冒充桌面版本。

正式集成仍需把菜单、启动脚本、确认器 ZIP、双目标 WPA 以及桌面 KC 纳入同一套新的安装、升级和恢复校验。旧无线发布清单不适用于新站点，不应绕过检查。还没有在设备上验证页面尺寸、触屏、真实显示、WPA 运行实例、系统菜单等待时间、DHCP 交接和整体回退。直接调用底层 JOIN 不携带点击证明，不能据此宣布已有真实用户授权。
