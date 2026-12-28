# 本次启动允许一个开放热点

这是可选的橙狐入口。独立启动与文件交换仍用原来的按钮。只有主动选择“macOS · 选择本次 Wi-Fi”才开始扫描。

1. 在平板上解锁主用户数据，打开橙狐重启菜单，点“macOS · 选择本次 Wi-Fi”。扫描期间可返回。
2. 用“上一个热点”和“下一个热点”翻页。核对网络名和 BSSID。同名网络也要逐一确认，不能仅凭名称判断。开放网络不提供无线链路加密，不要用它传输敏感信息。
3. 在扫描完成后 60 秒内滑动确认。只允许屏幕上刚刚显示的目标用于这一次启动。无可用结果、失焦、锁屏、超时或返回时请重新扫描。
4. 进入 macOS 后，仍需在系统 Wi-Fi 菜单手动选择同一热点。滑动本身不会发起连接，也不会批准其他热点。启动超过许可窗口，或无线设备和配套发生变化时，重新选择。

要在同一次开机时交换文件，可用[联动确认页](REC-COMBINED.md)。进入桌面后若系统先请求了其他接入点，WIFI-17 在授权仍有效且这次扫描完全有效时拒绝该请求，并保留原选择。请重新扫描再点原来的热点，授权计时不会延长。驱动收到的网络名和接入点地址无法单独证明是哪种操作发出的请求。请只批准本次确实可以连接的热点。

## 交接规则

- [页面](../tools/boot-menu/wifi/approve/menu/page.xml)沿用橙狐列表项、翻页按钮和启动滑块。[菜单逻辑](../tools/boot-menu/wifi/approve/menu/menu.cpp.in)只让一次短寿命的工作线程调用同步扫描。取消立即阻止确认，待扫描返回即丢弃结果。前一次扫描尚未退出时不允许再次扫描，也不允许独立启动抢占无线资源。
- 网络名和 BSSID 从 [授权组件](../tools/boot-menu/wifi/approve/yudi-approve.hpp)临时取得，直接绘制。界面变量和日志不保存目标名称。特殊字节以可见形式显示。仅在名称、BSSID 都绘制并完成翻屏后允许确认，翻页会清空这个标记。预览页禁止橙狐截图、远程抓帧和录制，进入覆盖层或收到控制通道输入会撤销选择。
- 既有启动预检仍先执行。确认后有 300 秒交接窗口。只有原有显示与输入交接成功、准备运行本次会话时才调用 `arm()`。授权失败不会悄悄改成其他目标。会话交还、预检拒绝和启动失败均清理本次选择。普通启动不产生 WLAN 许可。

## 离线重建

`MENU` 指向带首次使用提示、暂停 MTP、文件交换的 FILE-9 临时菜单目录，里面已有 `gui/`。如果启用首次领取访达助手，先在单独的临时菜单目录叠加 FILE-10，再对该目录运行生成器。不要对已配对的原目录直接应用补丁。

```bash
set -eu
W="$PWD/out/rec-wifi-menu-example"
D=tools/boot-menu/wifi/approve
mkdir "$W"
python3 -IB "$D/menu/stage.py" menu "$MENU" "$W/menu.patch"
YUDI_WIFI_MENU="$MENU" YUDI_FLOW_OUT="$W" python3 -IB tests/test_fox_wifi_menu.py -v
```

[回放](../tests/test_fox_wifi_menu.py)需要以 FILE-9 为输入。它自行在临时副本上构造第二份带 FILE-10 的菜单。两种布局分别验证原入口保留、扫描中返回、空结果、翻页后尚未翻屏、过期、录屏、远控、灭屏、授权失败、正常交接与普通启动。只使用合成热点和替身授权组件，不启动无线设备。

## 组合安装与恢复

此选项需要带 `rec-wlan/yudi-wifi-offers` 的 B13 `fki-loans-v1` 安装器。[可选 WLAN 装配](REC-JOINT-INPUT.md#可选-wlan-装配)介绍本机输入，访客 KC 用 `--variant wifi15` 构建。保留已验证的旧镜像和原配套。使用者只需匹配成套产物，下列命令供本地开发者在 WSL 核对。Actions 的安装器作业负责构建宿主模块、WPA 和预扫描器，橙狐基础构建、访客 KC 和私有固件仍需本地准备。

变量沿用 [FILE-9 联合装配](REC-FILES.md#文件菜单联合装配)。`KIT` 是带首次使用提示的基础镜像的 `kit/`，`INSTALLER` 是新版安装包，两者用途不同。请用新目录。以下步骤不刷写设备。

```bash
set -eu
M=tools/boot-menu
NEXT="$PWD/out/rec-menu-approval"
IMAGE="$PWD/out/rec-image-approval"
PREPARED="$PWD/out/rec-prepared-approval"
YUDI_REC_APPROVE=1 YUDI_REC_FILES=1 bash "$M/relink-mtp.sh" \
  "$FOX16" "$ORIGINAL_BUILD" "$NEXT" --history "$KIT"
YUDI_REC_APPROVE=1 YUDI_REC_FILES=1 YUDI_REC_KIT="$INSTALLER" \
  YUDI_REC_ACCESSIBILITY=1 YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 \
  bash "$M/repack-panel.sh" "$FOX16" "$ORIGINAL_BUILD" "$IMAGE" --history "$NEXT"
python3 -IB "$INSTALLER/prepare.py" --rec-state "$STATE" --firmware "$FIRMWARE" \
  --output "$PREPARED" --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$IMAGE" "$PEN" "$SCAN" \
  --rec-wlan "$ROUTE_KC" --rec-files
python3 -IB "$INSTALLER/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$PREPARED"
```

结果应为 `YUDI_REC_PAIR_OK`，核对 `approval=one-open`、`wifi=route-v2`、`exchange=single-selection-v1`。本次参考构建回读 16 项恢复环境文件和 79 项启动文件。从同版无授权菜单的续租包升级时，镜像改动为恢复程序、重启页和[预扫描器](REC-WIFI-OFFERS.md)。启动包改动为 `auto.sh`、WPA 和两份 `REC-INPUT` 清单。恢复时必须将镜像和配套一并换回。无授权页面或已取消选择时，仍可离线启动。

### 本次可复现的证据

- 预扫描由已经验收启动清单的橙狐发起。无线站点先于桌面启动，必须在拉起 WPA 前就启用与访客通信的接口。普通启动继续沿用原检查。预扫描只把筛选结果交给菜单，Wi-Fi 名称不进入命令参数和测试日志。
- 菜单使用持续时钟，核对当前启动包、无线接口、站点进程及本次启动身份。在实际交接时原子写入单次授权。站点认领时取消文件路径，连接前再次核实授权者仍在，匹配此次扫描结果和完整目标。菜单进程中止、站点身份变化、超时或错误目标均不能复用本次授权。
- `tests/test_fox_wifi_choice.py` 验证选择与生命周期，`tests/test_fox_wifi_permit.py` 联合回放实际 C++ 授权写入和站点消费。`YUDI_INSTALLER_DIR="$INSTALLER" python3 -IB tests/test_fox_wifi_boot_menu.py -v` 在合成恢复环境运行下载包的入口脚本。回放不访问真实电台。
- 本次集成的是 FILE-9，首次领取工具和休眠后输入重置另有独立实验。一次预授权只适用于本次启动选中的一个开放热点。尚不能承诺 macOS 后台自动关联、原生菜单交互、加密热点、免重启换网或断线自动恢复。上线前还需实测解密后的权限、菜单可见性、关联、路由、DNS、应用联网与离网清理。
