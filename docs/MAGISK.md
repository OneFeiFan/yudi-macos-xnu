# 用 KernelSU 或 Magisk 启动 macOS

在管理器的 **Yudi macOS Launcher** 卡片点击「操作」。模块会检查当前会话，启动已选工作盘并打开 Anland。桌面通过本地连接显示，无需外网。

第一次设置启动按钮，请先按[安装指南](INSTALL.md#首次登录和解锁)确认桌面可交互。通过 `upgrade` 试用新版本时，请使用[升级确认或回退](UPGRADE.md)，跳过本页的默认盘设置。

## 确认按钮将启动哪一版

安装或更新模块会保留原启动选择。直接试启动成功后，按钮仍可能指向另一张工作盘。新版安装器在 `YUDI_SHARED_FRAME` 后显示 `YUDI_SELECTION`，也可在同一次安装的运行期间用 `python3 -B yudi.py status` 查看。

- `match` 表示按钮指向已核对的本次运行版本。
- `different` 或 `unset` 表示默认项不同或尚未选择。`live` 是运行版，`default` 是按钮默认版。要保留本次运行版，确认桌面正常后按下方步骤操作。
- `unknown` 或 `pending` 表示配置无法核对或升级尚未完成。先查配置或处理[待确认升级](UPGRADE.md)，暂勿点击启动。

## 首次设置

在电脑上打开首次安装使用的安装包目录。若安装时指定过 `--state`，以下每条命令都加上相同的路径。

1. 保存工作并正常关闭 macOS。等访客退出后运行 `python3 -B yudi.py module`。已有相同模块时会跳过。也可在管理器内安装 `components/yudi-macos-magisk.zip`。
2. 如果模块显示待生效，按管理器提示重启 Android，重新连接并授权 ADB。确认模块已启用，保持 macOS 关闭。
3. 运行 `python3 -B yudi.py select --confirmed-desktop`。工具先保存原配置，再检查并设置默认工作盘。
4. 在平板点击模块卡片的「操作」。检查 Anland 中的窗口能否移动和重绘。

## 从按钮启动时检查运行环境

在测试平板上，KernelSU 3.3.1 从管理器启动时会继承前台应用的 CPU 分组，电脑直接执行脚本时使用系统分组。从 `0.2.0-alpha.2` 起，启动器会在加载 XNU 前核对并调整自身的分组，管理器与其他应用保持原样。

如果按钮提示 `Missing yudi CPU groups`、`Cannot join` 或 `Host CPU groups did not take effect`，本次启动会在加载访客前停止。请保留提示，附上 Android 版本、管理器和模块版本[报告问题](../CONTRIBUTING.md)。只更新启动模块可用[随包的更新命令](UPGRADE.md#单独更新启动模块和-anland)，无需重传磁盘。

## 恢复启动选择

正常关闭 macOS，在上次执行 `select` 的安装包目录运行 `python3 -B yudi.py restore`。原来没有默认盘时会恢复为未选择状态。如果默认项已经被其他操作更改，工具会停止。

请保留旧运行目录、工作盘和对应的 keystore。`restore` 只恢复启动选择。需要撤销运行组件升级时用 [`rollback`](UPGRADE.md#4-出现问题时回退)。

## 查看设备状态

在支持 WebUI 的 KernelSU 管理器中打开本模块，点 **刷新状态** 即可查看最近一帧、虚拟网卡收发总量、平板电量和安卓可用内存。只在打开页面或点击刷新时读取本机信息，不上传数据。

- **内核已加载** 表示 XNU 已加载，尚不能确定桌面是否可用。
- **等待首帧** 表示匹配到本次启动的显示桥，还没有可读的帧记录。
- **共享单拷贝** 只描述最近写入日志的那一帧。画面静止时帧号可以不变。仍需在平板上确认实际画面。
- 虚拟网卡已启用只表示链路已打开。外网访问取决于[访客联网配置](DEVICE-KIT.md)和安卓网络。

## 检查更新

支持 [WebUI](https://kernelsu.org/guide/module-webui.html) 的 KernelSU 管理器可打开 **Yudi macOS Launcher → WebUI → 检查更新**，按需勾选预发布版。此入口只查询 [GitHub Releases](https://github.com/OneFeiFan/yudi-macos-xnu/releases)，没有发布记录时可从 [Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 获取安装包。下载和升级在电脑上完成。

## 手动装配的工作盘

<details>
<summary>仅适用于按分步安装说明生成了 candidate.conf 的维护者</summary>

确认共享帧持续更新、Finder 可交互，正常关闭访客并启用启动模块。沿用[分步装配](DEVICE-KIT.md#分步安装和排障)的 Bash 会话、`dev` 数组和 `work` 目录。下列命令直接调用随包的 `select-kit.sh`，与安装器使用同一套检查和备份逻辑。

```bash
set -euo pipefail
cfg="$work/prepared/candidate.conf"
rev=$(sed -n 's/^revision=//p' "$cfg")
sha=$(sed -n 's/^launcher_sha256=//p' "$cfg")
[[ $sha =~ ^[0-9a-f]{64}$ && "$rev" == "kit-${sha:0:16}" ]]
"${dev[@]}" shell "su -c 'sh -s -- select $sha'" < select-kit.sh
```

如果需要恢复，停机后使用同一个 `sha` 执行下列命令。

```bash
"${dev[@]}" shell "su -c 'sh -s -- restore $sha'" < select-kit.sh
```

</details>
