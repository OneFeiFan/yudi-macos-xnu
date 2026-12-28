# 一次启动选一份文件和一个开放热点

FILE-11 是给 [FILE-9 文件交换](REC-FILES.md) 与 [WIFI-16 单次授权](REC-WIFI-MENU.md) 增加的可选界面。需要同批的橙狐和运行件，访客内应已有 `Exchange.command`。本候选不叠加 FILE-10 的首次领取入口。

## 平板操作

1. 在橙狐解锁主用户数据。进入重启菜单，选择“发送一份文档”或“接收一份文档”。发送时在 `Download` 选择一份普通文件，接收时核对将要生成的新副本。
2. 在文件确认页点“同时选择一个开放 Wi-Fi”。如果只想交换文件，可直接滑动原文件页。只想授权热点时使用原来的 Wi-Fi 入口。
3. 等待扫描结束。用“上一个开放热点”和“下一个开放热点”选择目标。核对文件方向、名称、授权码、热点名和 BSSID。开放网络不提供无线链路加密。不要用它传输敏感信息。
4. 在文件选择后两分钟内、且在扫描结束后 60 秒内，滑动确认两项。翻页不延长时间，返回取消两项。文件授权码只在本机显示，勿写入日志或传给他人。
5. 进入 macOS 后，在系统 Wi-Fi 菜单选择刚批准的热点。打开 `Exchange.command`，选择对应方向和新路径，再输入原文件码。连接热点和交换文件仍需各自操作，任一操作没有完成时，先检查对应结果。传输中断后应核对目标是否已有副本。

## 失败时会发生什么

- 同一页完整绘制文件方向、名称、授权码、热点名及 BSSID，且翻屏后才能确认。扫描中返回、失焦、覆盖层、屏幕关闭、录制或远程操作都会使当前选择失效。取消后重新选择，不会退回只执行其中一项。
- 选择时保留原文件描述符。联动时记录方向、原选择期限和源文件身份，不再复制授权码或文件名。确认及启动前再次检查目录项、文件描述符、链接数、状态变更时间和长度。替换、改写或移走源文件均会阻止本次启动。接收时继续用原收件箱和无覆盖发布流程。
- 原启动预检通过且橙狐交出输入和显示后，才准备文件控制套接字和一次热点许可。若热点批准失败，刚建立的文件通道也会撤回。失去配套或启动失败时清理本次资源。已经在访客内完成的传输和网络操作不相互回滚。
- 普通启动、单独文件交换和单独批准 Wi-Fi 均保留。文件交换走原本机虚拟网卡与单次通道，未新增网络监听、常驻服务或工作盘写入步骤。

## 装配一个可恢复的组合

按[无线菜单装配](REC-WIFI-MENU.md#组合安装与恢复)准备变量、同批安装包和全新的 `NEXT`、`IMAGE`、`PREPARED` 输出路径。在该节命令前增加下列设置，重链和重打包时均需保留它。保持原有 `YUDI_REC_FILES=1`、`YUDI_REC_APPROVE=1` 等参数。

```bash
export YUDI_REC_JOINT_MENU=1
```

需要同时启用[唤醒后输入恢复](REC-INPUT-RESUME.md#带快捷键的镜像)时，仅在重打包时加 `YUDI_REC_WAKE_INPUT=1`。每次换镜像都要重新生成启动包。只改了输入时，可复用同一份 `NEXT`。重链脚本会生成 `menu/combined-menu.patch`，重打包脚本独立重建并比较。装配时还会检查合并页的五个显示字段、按钮、滑块和可执行文件标记。`--check-pair` 应显示 `one-open` 和 `single-selection-v1`。单独选网的上一版也有这两个值，须同时核对镜像摘要和 `yudi_combined_review` 页面。用完可执行 `unset YUDI_REC_JOINT_MENU YUDI_REC_WAKE_INPUT`。

自行更新无线组件时，按顺序调用 [rec-wlan.py](../tools/boot-menu/rec-wlan.py) 的 `pair` 和 [rec-files.py](../tools/boot-menu/rec-files.py) 的 `--build`，见[安装器组装脚本](../.github/scripts/install-kit.sh)。即使文件助手本身未变，文件配套也绑定无线构建记录。请勿复制另一版 `rec-files/`，否则组装会拒绝。恢复时使用原镜像与其对应的原启动包，按[复原说明](REC-OFFLINE-RECOVERY.md)操作。

本地离线结果可用 [test_fox_input_pair.py](../tests/test_fox_input_pair.py) 的 `Pair.test_local_update` 复核。`YUDI_REC_COMBINED` 指向同时包含 `image/`、`prepared/` 的新构建目录，`YUDI_REC_PREVIOUS_IMAGE` 指向原镜像目录，`YUDI_REC_PREVIOUS` 指向原启动包目录。`YUDI_REC_CHANGE=joint` 适用于下表第二行，`wake` 适用于第三行。摘要是这台机器的记录，其他设备需核对各自的完整摘要。

| 配套 | 镜像摘要开头 | 启动包 | 与上一行的差异 |
| --- | --- | --- | --- |
| 两个独立入口 | `c4d45493` | `kit-1d928a307072d7f8` | 对照 |
| 同一次选择和 WIFI-17 | `321eec93` | `kit-e16cda839f4a4ba2` | 恢复程序与菜单变化。启动包复用 76/79 项，增量 379,583 字节 |
| 再启用输入恢复 | `55c110bc` | `kit-8d06210d81b27888` | 仅替换输入程序。启动包复用 77/79 项，增量 7,990 字节 |

两次离线升级都拒绝交叉混装，能从切换中断继续，也能恢复原选择。三版均未在平板验证。

## 重建和验证

`MENU` 指向已叠加 FILE-9 和 WIFI-16 的同一份增量输入目录，例如 `out/rec-return-1228/link/menu`，应包含 `gui/pick.hpp` 和 `gui/yudi-approve.hpp`。输出目录需全新。下面只生成可选补丁并在隔离副本回放。

```bash
set -eu
W="$PWD/out/rec-combined-example"
mkdir "$W"
python3 -IB tools/boot-menu/wifi/approve/combined/stage.py menu "$MENU" "$W/combined.patch"
YUDI_COMBINED_MENU="$MENU" YUDI_FLOW_OUT="$W" python3 -IB tests/test_fox_combined_menu.py -v
```

[生成器](../tools/boot-menu/wifi/approve/combined/stage.py)将[联动状态](../tools/boot-menu/wifi/approve/combined/combined.cpp.in)和[独立确认页](../tools/boot-menu/wifi/approve/combined/page.xml)合入既有 GUI。集成时在新的临时菜单目录应用这一份补丁，重新编译 `gui.cpp`、`pages.cpp`、`action.cpp` 和 `text.cpp`，并同步对应的 `gui/theme/portrait_hdpi/pages/reboot.xml`。原文件页增加 `combined_scan`，联动页 `yudi_combined_review` 的操作为 `combined_previous`、`combined_next` 和 `combined_accept`。打包需同时核对界面、恢复程序和配套记录。

[离线回放](../tests/test_fox_combined_menu.py)使用原输入的 `Pick`、`Choice` 与生成的菜单动作，替换显示、扫描数据、设备身份、启动命令和测试路径。合成回放实际创建私有 Unix 套接字和临时授权记录。覆盖发送、接收、两种单独启动、普通启动、扫描取消、过期、失焦、未翻屏、文件变更、抢占工作目录、设备身份变化和启动失败。另以 Clang 对两个生产头及生成动作做语法检查。这些结果不包含实机触摸、完整的橙狐运行、真实网络关联、访达收发或实际访客启动。

## 文件上传中途断网与恢复

[离线联测](../tests/test_fox_combined_flow.py)让一个 `xnu-net` 轮询同时承载两条 TCP 流。访客使用同一个已确认租约、相同源端口和目的端口。`192.168.77.4:8080` 使用原文件协议，`192.168.77.5:8080` 是仅供测试的普通流量对端。第二个地址只在[隔离夹具](../tests/fox_combined_flow.c)中注册，落点为临时的私有 Unix 套接字。真实安装包没有此服务。

- 从配套安装包核对 `xnu-net` 与授权控制器的 SHA-256。夹具直接包含对应的网络构建源码，调用原 `rec_serve`、`rf_attach`、`pick_join` 和 ARM64 libslirp。运行实际打包的授权控制器。只替代虚拟网卡、外网对端和租约目录的所有者及路径，使用实际 inotify 事件。
- 上传一份 74,286 字节合成文件，在上传中途断开和恢复。文件在本机继续传输。即使第二个访客接口也拿到有效租约，仍不能接手当前文件会话。访客收到回执，双方完成 FIN 和末次 ACK 后，原控制器退出，主轮询继续。再断开和恢复一次，旧连接迟到数据和新连接均不能复用旧授权。
- 普通流量在文件操作前、操作中、恢复后、文件控制器退出后以及第二次恢复后共完成五次双向回显。轮询同一轮先处理租约变更，再处理以太帧。用例特意把一次普通 TCP 纯确认包推迟到断开后，要求它被拒绝。其他边界用同一以太帧队列上的 ARP 应答确认先前的帧已交付，不跳过未知帧。上传副本逐字节一致，同名输出没有重复生成。
- 该用例未发现两条流互相阻塞或文件许可被其他接口、旧连接复用。未测试真实路由、上游 DNS、热点漫游、实际外网或硬件断电。夹具限制 libslirp 转发并禁用 DNS，不需要网络接口、特权、设备或真实文件。

复现时，`STATION` 是 FILE-9 采用的无线工具链目录，`YUDI_FILE9_BUILD` 是同批原始构建目录，需保留 `inputs.sha256` 中的输入路径。`YUDI_FILE9_KIT` 指向已配对安装包的 `rec-files/`。使用主仓下的全新输出目录。示例只编译夹具，原安装包只读。

```bash
set -eu
bash tests/run_fox_combined_flow.sh "$STATION" "$YUDI_FILE9_BUILD" \
  "$YUDI_FILE9_KIT" "$PWD/out/rec-combined-flow-example"
```
