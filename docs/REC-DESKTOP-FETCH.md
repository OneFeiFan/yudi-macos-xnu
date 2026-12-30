# 离线领取 Wi-Fi 确认器

桌面确认版的首次启动遇到一个实际困难。用户还没有连上 Wi-Fi，却要先拿到确认器。现在可以通过[橙狐的首次领取入口](REC-ONBOARD.md#第一次操作)一次拿到确认器和访达助手。沿用平板内部的文件通道，不需要 ADB、互联网或另一个下载服务。此功能是可选的离线候选，未在平板安装。

## 拿到配套安装包后

1. 确认安装记录中 `bundled_wifi_client=true`，并核对 `desktop` 为早期配套的 `desktop-power-v1` 或[重新扫描版](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-SWITCH-DELIVERY.md)的 `desktop-rescan-v1`。普通安装包只有文档助手。若已能访问配套安装器，可直接取 `rec-files/Yudi-Exchange.zip`。
2. 若通过橙狐领取，进入“macOS · 首次领取访达助手”，核对后滑动确认。按[首次领取说明](REC-ONBOARD.md#第一次操作)在 macOS 上下载。输入本次领取码。核对可信安装包 `rec-files/files.json` 的 `finder` 与 `shasum -a 256 Yudi-Exchange.zip` 一致后，解压到新目录。
3. 保留旧版，将新目录内的 `YudiWiFiConfirm.app` 移到自己的“应用程序”文件夹或其他长期保留的本地位置。打开“确认 Wi-Fi 请求”，先处理定位权限提示。如应用无法打开，保留旧配套并记录系统提示，不要降低系统安全设置。
4. **领取和连接分别授权。** 首次领取只下载工具，不会连接热点。下次进入橙狐时批准一个开放接入点。如果装有[双选配套](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-SWITCH-DELIVERY.md)，也可以依次确认两个接入点。进入桌面先打开确认器，从系统 Wi-Fi 菜单选中该网络，再回到确认器核对地址。请求最长有效 15 秒。详细操作见[桌面确认器](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-WIFI-UI.md#怎样选网)。

## 历史版本

以下结果对应旧版恢复镜像和助手。菜单叠加与安装包派生入口已退出，旧装配记录见主仓提交 `cffb2de92319` 的本页。当前镜像使用[橙狐独立配方](../tools/reproduce/fox/README.md)。

## 如何核对

可用 QEMU、curl、Perl 和 unzip 离线回放。使用短路径作临时目录，避免超出 Unix 套接字的长度限制。可另设 `YUDI_STARTDAY` 和 `YUDI_ONBOARD_BASE` 运行[完整菜单处理回放](REC-FIRST-SAVE.md#离线复现)。

```bash
export YUDI_INSTALLER_DIR="$INSTALLER" YUDI_FETCH_CLIENT="$work/ui"
export YUDI_ONBOARD_BUILD="$work/delivery/first" YUDI_FIRST_FLOW="$work/delivery/pick/flow"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
export YUDI_PICK_BUILD="$PWD/out/short"
mkdir -m 700 "$YUDI_PICK_BUILD"
export TMPDIR="$YUDI_PICK_BUILD" YUDI_SAVE_OUT="$YUDI_PICK_BUILD"
python3 -IB tests/test_fox_fetch_client.py -v
python3 -IB tests/test_fox_file_bundle.py -v
python3 -IB tests/test_fox_first_save.py -v
```

离线实测用 curl 领取 95,807 字节的 ZIP，解压后可执行文件与配套 UI 一致。核对了程序入口、权限和定位用途说明。已拒绝被改动或链接到外部的客户端、错误 KC、缺失配套和混装。普通客户端仍为 17,645 字节。真实 macOS 启动应用、授权、系统菜单、关联和联网均待确认。

| 版本 | 恢复镜像摘要前缀 | 启动包 | ZIP 摘要前缀 |
| --- | --- | --- | --- |
| 带确认器 | `ac91d6f3` | `e7560e755530d312` | `e979e982` |
| 上一版，需另备确认器 | `ebbfd8e4` | `01b6ebc47a5f3751` | `4821cb6e` |

本次恢复镜像只改变 ZIP 和 `yudi-file-first`。启动包复用 77 项，增量 8,658 字节。已离线演练拒绝交叉配对、中断恢复及退回。恢复请同时选回匹配的镜像与启动包，保留用户文档。两组都依赖桌面确认。要取消桌面实验，请退回[不依赖确认器的电源版](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-WIFI-UI.md#与电源及手写笔的联合配套)及其配套恢复环境。以上操作不自动修改工作盘、应用权限或现役系统。
