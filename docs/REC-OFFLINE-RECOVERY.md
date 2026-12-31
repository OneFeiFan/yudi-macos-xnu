# 在橙狐查看记录和恢复上次启动项

本页记录旧菜单的离线候选。当前桌面包和回退版本见[开发基线](CURRENT.md#26b123-开发基线)。

2026-12-28 · `6a495b83` 之后的源码候选。新版橙狐已增量构建并完成离线联调，尚未在平板上验证。此前 16 GB 机型进入 Finder、正常关机返回橙狐的结果见[双启动记录](DUAL-BOOT-STUDY.md)。

## 查看记录

1. 用原恢复组合键进入橙狐，解锁主用户数据，等写入、升级等任务结束。
2. 在重启菜单打开 **macOS · 上次独立启动记录**。页面显示最近一份可核实的记录，返回键或主页键退出。打开页面不会重启、运行 macOS、修改默认版本或写入磁盘镜像。
3. 记下阶段和原因码。页面只显示历史信息。**初检失败不会更新记录**，写入失败时也可能仍显示较早的结果。

旧版菜单里的「macOS · 仅检查」在新版改名为「重启到 Android 后检查 macOS」。滑动确认会写入一次性请求并重启，之后需解锁 Android 主用户。只看记录时不要选择它。已退役的 Android 兼容入口使用 `.fox-result`。现用原生入口的会话记录在 `/data/adb/yudi-native/.recovery-result`，旧入口的记录不能用作本轮回执。

## 如何判断

| 页面或原因码 | 含义与建议 |
| --- | --- |
| 无记录、无法核实、版本不符 | 可能未通过初检、记录不可用、升级未结束或选择已改变。保留原盘和备份，别凭旧结果判断当前版本 |
| 缺少结束回执 | 只知道最后阶段。即使收到共享帧和 KMS 提交回执，也不能确认实际像素、Finder 或关机 |
| `graphics`、`preflight`、`unpaired` | 检查分段 B13 安装包、工作盘身份及可用内存。通用预检失败不能定位到单个组件 |
| `disk`、`state`、`logs`、`collision` | 检查工作盘、私有状态目录和会话记录。不要格式化数据或替换原盘 |
| `space` / 72、`battery` / 73、`storage` / 74 | 分别对应宿主空间不足、低电量放电、存储状态或检查异常。参见[存储与电量保护](REC-STORAGE.md)。先处理提示，别清空工作盘或密钥 |
| `native-timeout`、`native-exited`、`display-lost` | 显示程序未就绪或已丢失，访客可能仍在运行 |
| `halt-unconfirmed`、`cleanup` | 未确认停机或资源释放。禁止强退、卸载工作盘、切换版本或自动重启 |
| 正常结束 | 该次会话已收到上屏、停机及脚本清理成功回执。不能证明新一次启动成功 |

[显示程序](../tools/boot-native/native.c)仍能收键时，同时按音量加减可请求正常关机。显示程序已退出时该组合键可能失效。若橙狐尚未重新接管屏幕，就无法用本页处理仍在运行的会话。

## 记录与回退边界

[前台脚本](../tools/boot-menu/yudi-recovery.sh)在 `run` 核验当前选择后开始写入 `/data/adb/yudi-macos/.recovery-result`，通过同目录临时文件替换，保存首次错误。断电时不保证最后一次更新已落盘。[读取器](../tools/boot-menu/yudi-once.hpp)限制私有目录为 0700、单链接普通文件为 0600，核对 root 归属、六行 `YUDI_REC1` 格式和 `active.conf` 完整启动器摘要。[菜单](../tools/boot-menu/orangefox.patch)仅显示本地化分类和白名单原因，不展示路径、摘要或会话标识。

## 无需电脑恢复上次启动项

上次记录页只读。**只有先前的包仍完整、与当前橙狐和同一工作盘配套，且盘内组件没有变化时，才适合用下面的菜单。**

1. 确认访客已经正常关机、主用户数据已解锁、没有挂起的升级或启动请求。在橙狐重启菜单打开 **macOS · 恢复上一启动项**。没有上次选择记录时无法恢复。
2. 核对屏幕上的当前版本和上次版本。显示的是启动器摘要的前 16 位。按返回或主页取消。滑动后会重新读取选择，[选择脚本](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/installer/select-kit.sh)持锁核对完整摘要、包内容、工作盘、图形配置、系统版本、应用载荷及信任缓存。打开页面后选择发生变化会拒绝执行。
3. 看到「已恢复上一次的默认启动项」后再自行选择独立启动。恢复只切换默认选择，不会重启、刷写橙狐、恢复盘内文件或修复损坏的系统盘。

若提示「未确认恢复成功」或操作中断，先核对当前选择和上次记录，避免重复滑动。中断可能发生在选择已经改变之后。配套不符时保留原选择和两套安装文件。旧包依赖旧橙狐的情况需先恢复对应镜像。涉及盘内更新时用[原升级流程](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/installer/runtime_update.py)的记录处理。参见[终端恢复与中断处理](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md#无需-android-模块的本地操作)。

## 离线验证

仓库根目录运行下列用例。前两项使用实际处理函数，替换设备路径和界面依赖。最后一项可选，需要提前准备可信的本地[联合镜像目录](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md)和 QEMU，测试会执行该镜像中的 Android 工具。

```bash
python3 -B tests/test_fox_status.py -v
python3 -B tests/test_fox_restore.py -v
YUDI_FOX_LOCAL_IMAGE="$B/image" QEMU_AARCH64="$(command -v qemu-aarch64-static)" \
  python3 -B tests/test_fox_arm64.py -v
```

新菜单必须配套编译 `recovery`。离线检查覆盖解包后的 11 个文件、页面取消、过期选择、忙碌和中断恢复。QEMU 用真实的 ARM64 shell、Toybox 和 awk 处理临时样本，不能确认实机触控、存储掉电行为或内核状态。

实机窗口先断开电脑，检查菜单布局、记录、返回和主页取消，确认没有生成 `.fox-next` 或改变默认项。仅在两套已知可恢复且配套的版本间确认一次切换，核对实际加载版本与正常关机回执。没有匹配前版时只验拒绝路径。
