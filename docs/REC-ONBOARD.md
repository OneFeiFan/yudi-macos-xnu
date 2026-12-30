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

以下为历史配套。旧版菜单装配与升级命令只适用于提交 `cffb2de92319` 的配套输入。当前镜像见[橙狐重建说明](../tools/reproduce/fox/README.md)。已有文件助手安装目录可用 `python3 -IB tools/boot-menu/files/onboard/kit.py "$INSTALLER" --verify` 核对。

| 本地离线核对 | 恢复镜像 | 启动包 | 核对内容 |
| --- | --- | --- | --- |
| 无首次领取 | `55c110bc` | `6e924934` | 原 16 项恢复资源、79 项运行文件 |
| 加入首次领取 | `52bf4299` | `be9279fc` | 18 项恢复资源、79 项运行文件，`onboard=finder-once-v1` |
| 加入桌面确认版访客 | `52bf4299` | `0db119a0` | 沿用旧助手，作为本次回退点 |
| 合并[保存确认](REC-FIRST-SAVE.md) | `ebbfd8e4` | `01b6ebc4` | 更新控制器与 ZIP，沿用桌面确认版配套 |

表中仅列摘要前缀，不能据此部署或混用镜像与运行包。保留实际装配回执以便恢复。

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
