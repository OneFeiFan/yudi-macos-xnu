# 在橙狐首次领取访达助手

带有“macOS · 首次领取访达助手”的配套橙狐可以把内置的 `Yudi-Exchange.zip` 送到当前平板的 macOS。无需电脑、ADB 或互联网。这个入口每次只允许领取内置包，普通收发和[文档与 Wi-Fi 联合授权](REC-COMBINED.md)仍使用各自的入口。没有该菜单时，可从配套安装包中的 `rec-files/Yudi-Exchange.zip` 取得同一份助手。

[带 Wi-Fi 确认器的可选包](REC-DESKTOP-FETCH.md)沿用相同入口。普通包只有文件助手。两个版本都不会自动安装应用或授权联网。

## 第一次操作

1. 在橙狐解锁主用户，打开重启菜单，选择“macOS · 首次领取访达助手”。确认文件名，记下屏幕显示的 16 位一次码。在两分钟内滑动启动，返回或回到首页可取消。
2. 进入 macOS，打开“终端”，切换到希望保存 ZIP 的目录。确认使用本机 REC 虚拟网卡，没有 VPN 或其他同网段路由冲突。从确认起 15 分钟内执行下面的命令。橙狐把命令分成两行展示，两行之间加一个空格。

   ```sh
   curl -q --noproxy '*' -fu yudi -OJ http://192.168.77.4:8080/get
   ```

3. 在密码提示处输入刚才的一次码。请勿输入登录密码或把一次码放进命令行。第一次有效连接会消耗授权，传输限时 90 秒。输错或超时后需在橙狐重新领取。
4. 成功后在终端执行 `open .`，双击 ZIP 解压，确保 `Exchange.command` 与 `choose.pl` 在同一目录。已存在的同名文件会保留。若下载中断，请换一个空目录重新领取，避免使用残缺文件。需要核对版本时，可将 `shasum -a 256 Yudi-Exchange.zip` 的结果与配套 `rec-files/files.json` 的 `finder` 对照。
5. 下次启动从橙狐选择[发送或接收文档](REC-FILES.md)，进入访达打开 `Exchange.command`。领取授权不能沿用。

## 装配 FILE-12

使用包含 `rec-onboard/` 的同批 B13 安装包。新版 [Actions 配置](../.github/workflows/install-kit.yml) 在 loans 构建中编译领取控制器，[组装脚本](../.github/scripts/install-kit.sh) 将它与 `rec-files/` 中的原包核对。本地已验证控制器与组装步骤，远端工作流尚未运行。橙狐重链和访客驱动仍由本地开发环境准备。

按[无线菜单装配](REC-WIFI-MENU.md#组合安装与恢复)准备全新的输出目录。在重链、重打包命令之前执行下列命令。保留原命令的 `YUDI_REC_APPROVE=1` 和 `YUDI_REC_FILES=1`。要复现下表的唤醒输入，在重打包时同时启用 `YUDI_REC_WAKE_INPUT=1`。

```bash
python3 -IB tools/boot-menu/files/onboard/kit.py "$INSTALLER" --verify
export YUDI_REC_JOINT_MENU=1 YUDI_REC_ONBOARD=1
```

重链会生成 `menu/onboard-menu.patch`。重打包会独立还原界面并核对生成的补丁，安装原文件助手与只读助手。无需手工叠加补丁。配套启动包仍选 `--rec-files`，需要电量时在同一次装配加上[电源配套](REC-POWER-WAKE.md#与无线笔和键盘一同装配)的 `--rec-power "$POWER"`。结束后执行 `unset YUDI_REC_JOINT_MENU YUDI_REC_ONBOARD YUDI_REC_WAKE_INPUT`。

| 本地离线核对 | 恢复镜像 | 启动包 | 核对内容 |
| --- | --- | --- | --- |
| 无首次领取 | `55c110bc` | `6e924934` | 原 16 项恢复资源、79 项运行文件 |
| 加入首次领取 | `52bf4299` | `be9279fc` | 18 项恢复资源、79 项运行文件，`onboard=finder-once-v1` |
| 加入桌面确认版访客 | `52bf4299` | `0db119a0` | 沿用旧助手，作为本次回退点 |
| 合并[保存确认](REC-FIRST-SAVE.md) | `ebbfd8e4` | `01b6ebc4` | 更新控制器与 ZIP，沿用桌面确认版配套 |

镜像摘要和启动包名只给出前缀，部署前须按本机成套核对。离线升级测试使用[联合菜单的环境变量](REC-COMBINED.md)，设置 `YUDI_REC_CHANGE=onboard`。恢复镜像只改菜单程序、重启页并新增两项资源。额外的 `mkbootfs` 配置仅为 ZIP 去掉可执行位。演练中旧版和新版不得混用。恢复时先换回对应恢复环境，再选回旧包。

最后两行之间的升级用 `YUDI_REC_CHANGE=save`。指定本轮的 `YUDI_REC_COMBINED`，上一轮的 `YUDI_REC_PREVIOUS`、`YUDI_REC_PREVIOUS_IMAGE` 和已确认来源的 `YUDI_REC_PREVIOUS_INSTALLER`。上轮安装器仅用于复核旧镜像。运行 `python3 -IB tests/test_fox_input_pair.py Pair.test_local_update`。本地演练复用 79 项中的 77 项，增量 8,662 字节。已拒绝交叉配对，并验证中断后的恢复。桌面确认器仍须[另装](REC-WIFI-UI.md)。

菜单补丁沿用 `first/stage.py` 的只读选择逻辑，修改 `gui/{gui.cpp,pages.cpp,action.cpp,pick.hpp}` 和 `gui/theme/portrait_hdpi/pages/reboot.xml`。重链时同时更新程序和界面。重启菜单的 `onboard` 进入 `yudi_onboard_review`，只有文件名与一次码都绘制并翻页后才允许 `onboard_accept`。此页没有选择热点、普通文档或目录的动作，失焦、录屏、远控、过期均撤销。文件收发仍交给 `yudi-file-picked`，只读领取单独交给 `yudi-file-first`。

`kit.py` 的 `export(build,kit)` 核对 FILE-10 输入回执、源码和配套运行库，生成 `rec-onboard/{yudi-file-first,onboard.json}`。`verify(kit)` 和 `install(kit, root)` 只依赖 Python 标准库及 `rec-files`、`rec-onboard` 两个目录。收据 `finder-once-v1` 保存 `inputs`、原 `files.json` 的摘要 `exchange` 和两项 `ram` 摘要。分发时还应由上层可信清单绑定收据、控制器、ZIP、实际橙狐及 XML。收据一致性本身不能证明来源。

`install` 先核对原四项，再在 `system/bin/yudi-files/` 增加 `yudi-file-first`（0755）与 `Yudi-Exchange.zip`（0644）。已有任一目标就拒绝覆盖。打包时二者均应为 root 所有的独立普通文件。需要撤销时回用原配套菜单和镜像，文档收发及工作盘不需要更改。

## 隔离复现

在本轮合成测试工作目录中执行。`FILE9_BUILD/flow` 是 ARM64 联测入口，`STATION/run` 含已配对运行库，`QEMU_AARCH64` 指向本机 qemu-aarch64-static。使用较短的绝对临时路径，以容纳 Unix 套接字名。

```sh
export YUDI_PICK_BUILD="$NEXT" YUDI_ONBOARD_BASE="$FILE11"
export YUDI_ONBOARD_BUILD="$FIRST" YUDI_FIRST_FLOW="$FILE9_BUILD/flow"
export QEMU_AARCH64 YUDI_RADIO_LIBS="$STATION/run"
python3 -IB tests/test_fox_onboard.py -v
```

十项隔离用例覆盖增量菜单与旧联合授权、取消和过期、拒绝串用、助手缺失或链接、安装碰撞和配套混用，以及真实 ARM64 控制器、libslirp 和主机 curl 经过合成以太网帧和私有 Unix 管道领取公开 ZIP。验证了收件目录重名保留、错误一次码和篡改拒绝、普通文档不能经 `/get` 获取。无线与启动使用替身。无线测试中两个替身共用 `runtime` 名称，单独按私有选择目录 0700 回放。实际运行的内置助手目录仍为 0755。

这些结果不覆盖真实橙狐触控、屏幕布局、macOS 自带 curl 的交互、访达解压与首次运行。网络回执也不能证明文件已落盘。实机验收需补齐这些步骤。
