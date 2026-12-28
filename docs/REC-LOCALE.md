# macOS 首次设置

## 在访达打开

新版 B13 独立安装包根目录的 `Yudi-Start.zip` 是可选工具。也可从 `Build public components` 的 `yudi-first-use` 构件单独取得。只把这个小压缩包复制到访客自己的下载文件夹，在 macOS 解压后双击 `Yudi-Start/Start.command`。如果已经看到这个文件，直接双击即可。保持目录内文件在一起。工具不需要平板连接电脑，不要求管理员权限。若系统阻止运行，请改用下面的系统设置路径。

1. 检查对话框中的本地日期、UTC 和时区偏移。它们来自同一台设备，不能证明时间准确。与已校时的手机对照。如有偏差，点“系统设置”，进入[通用 → 日期与时间](https://support.apple.com/zh-cn/guide/mac-help/mchlp1124/27/mac/27)核对时区和时间来源。工具只读时钟。
2. 要切换语言，点“设为简体中文”，核对提示后再次确认。关闭或取消不写偏好。工具既不会自动退出账号，也不更改登录窗口。保存工作后自行重新登录。
3. 要撤销，再次双击同一文件，点“还原语言”并确认。若已有备份，仅提供还原。手动调整过语言时会拒绝覆盖。删除工具不会自动还原设置。需要还原时请先完成这一步。

### 手动设置

在访客 macOS 已登录的桌面操作。最简单的做法是进入 **System Settings → General → Language & Region**，在 Preferred Languages 里添加简体中文并将它排到第一位。保留原有语言和地区。需要拼音时再到 **Keyboard → Text Input → Edit** 手动添加。保存工作后按系统提示重新登录。

平板未连接实体键盘时，请参考[在登录窗口和桌面使用屏幕键盘](https://github.com/OneFeiFan/yudi-macos-xnu/blob/codex/gpu-b13-source/docs/REC-KEYBOARD.md#没有实体键盘时登录和输入中文)。

## 可选的可撤销脚本

将同一目录内的 `user-language.sh`（仓库内位于 `tools/boot-menu/locale/`）复制到该用户的下载文件夹，在 macOS 的“终端”执行。不要在安卓、橙狐或管理员控制台执行。

```sh
cd "$HOME/Downloads"
/bin/sh user-language.sh
```

默认只显示地区、语言顺序及是否有备份。**要让简体中文成为首选语言**，在当前目录执行以下命令。

```sh
/bin/sh user-language.sh prefer-hans
```

- 已有 `zh-Hans`、`zh-Hans-CN` 等明确标注简体的项目时，把列表里最早的那一项原样移到首位。如果已经排第一，不写入也不另建备份。
- 只有繁体中文、粤语或其他语言时，在开头插入 `zh-Hans`。原有条目的相对次序和地区后缀均保留。例如 `en-GB, zh-Hant-TW, zh-Hans-CN` 会变成 `zh-Hans-CN, en-GB, zh-Hant-TW`。
- 旧命令 `/bin/sh user-language.sh apply` 仍然只在完全没有中文时添加简体。已有繁体或排在末尾的简体时保持原状。

两种操作都只改当前用户的 `AppleLanguages`，不改 `AppleLocale`、输入法、系统和登录窗口。脚本不会自动注销。已打开的应用可能需要重启。

## 撤销

在同一账号下执行 `/bin/sh user-language.sh restore`。脚本保留原有个人备份路径 `~/.yudi-AppleLanguages-v1`。旧版 `apply` 的备份只含原语言列表。`prefer-hans` 另在第一行记下简体原来的序号，0 表示本次新加。不要手动改写备份。

恢复前会核对备份的所有者和格式，并按原操作重算写入后的完整列表。只有当前列表与重算结果一致时才还原。若写入中断、当前仍是原列表，撤销时只清理已核对的备份。备份损坏、序号不匹配或用户后来改过语言顺序时会拒绝覆盖。此时请根据备份中的语言列表在系统设置中手动调整。

遇到 `busy` 请等已有操作结束。仅当确认脚本已退出且异常中断留下空锁目录时，执行 `rmdir "$HOME/.yudi-AppleLanguages-v1.lock"`。

范围限于默认家目录、前台 Finder 已运行的普通本地用户。找不到明确的语言数组或识别不了格式时会拒绝写入，请使用系统设置。`python3 tests/test_fox_locale.py` 用临时模拟偏好验证行为，尚未在真实访客中写入或验收中文界面。

## 构建和验收

在源码根目录执行 `python3 -IB tools/boot-menu/locale/pack.py Yudi-Start.zip`。输出路径须空闲，压缩包内仅含三个脚本、本说明和 GPL 许可。`python3 -IB tests/test_fox_first_use.py Finder -v` 在临时目录模拟访达、系统偏好和对话框，运行实际入口及语言调整脚本。对话框使用 AppleScript [标准命令](https://developer.apple.com/library/archive/documentation/AppleScript/Conceptual/AppleScriptLangGuide/reference/ASLR_cmds.html)。手动触发公开组件构建时另用 Mac 编译脚本，不打开窗口。实际首次启动、系统许可、偏好生效和重新登录后恢复仍待实机验证。
