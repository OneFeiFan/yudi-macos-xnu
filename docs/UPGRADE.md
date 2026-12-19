# 在原工作盘升级运行组件

适用于已用安装包装好 macOS 27.2（26B123）的 yudi 平板。升级可替换显示桥、图形服务、运行时模块、访客内核集合（KC）、插件和网络组件。无需重传系统盘，macOS 版本和 Android 启动分区保持不变。

> [!WARNING]
> **升级前先做冷备份。** 新旧组件共用工作盘，回退无法撤销盘内文件的变化。请保留原运行目录、两版安装包、各自的状态目录和密钥。实机已验证差异暂存，完整的升级确认与回退仍需实机验证。

## 1. 取得安装包并检查版本

B13 为可选实验套件。手动运行 **Build yudi installation kit** 并选 `graphics = b13`。在新包中确认 `guest/release/MANIFEST.json` 的 `graphics` 为 `b13`。保留旧安装目录和升级前的工作盘备份。旧式手工部署缺少安装器的版本记录，不能直接使用原地升级。此流程保留原有 macOS 版本及数据。

在 x86_64 Linux 或 WSL2 准备 Python 3.10 或更新版本和 ADB。开启平板 USB 调试并允许 ADB 使用 root。选一种方式获取新包。

- **Actions**　从 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 选择 `main` 上的成功构建，下载 **yudi-install-kit** 并解压到新目录。旧包缺少 `updates.py` 时也用此方式。
- **Releases**　支持 WebUI 的 KernelSU 管理器可在 **Yudi macOS Launcher → WebUI → 检查更新** 查看[已发布的运行包](https://github.com/OneFeiFan/yudi-macos-xnu/releases)。需要预发布版时勾选对应选项。将页面提供的下载命令复制到电脑上，在**旧包**目录执行。

<details>
<summary>从 Releases 下载差异包</summary>

将示例标签换成实际发布的版本。输出目录必须尚不存在。

```bash
tag=runtime-v1.2.3
python3 -B updates.py fetch --tag "$tag" --output "../$tag"
cd "../$tag"
```

下载器复用内容相同的组件组，下载有变化的 ZIP，核对 GitHub 资产摘要和项目清单。校验通过后才生成新目录。WebUI 只显示最近 50 条发布记录中包含完整运行包的版本。

</details>

## 2. 暂存差异，保持当前桌面运行

让原版 macOS 保持运行。打开**新包**目录，在同一个 Bash 终端中执行后续步骤。每次升级使用新的状态目录，记下 `state` 路径。

```bash
rev=$(python3 -c 'import json; print(json.load(open("REVISIONS.json"))["installer"])')
profile=$(python3 -c 'import json; print(json.load(open("guest/release/MANIFEST.json")).get("graphics","legacy"))')
state="$HOME/.local/share/yudi-kit/upgrade-$profile-$rev"
python3 -B yudi.py upgrade --state "$state"
```

安装器从当前会话识别工作盘，请勿传 `--disk`。默认沿用原 DNS 配置，可加 `--network-dns auto` 改用平板当前 DNS。已有新版配套包时可加 `--firmware /完整路径/配套.zip --offline`。

| 输出 | 如何处理 |
| --- | --- |
| `YUDI_CHANGE` | 查看是否写入访客、复用文件数和传输量。平板仍需留出一套运行组件的空间 |
| `YUDI_ALREADY_CURRENT` | 已是当前版本，到此结束 |
| `YUDI_UPGRADE_READY` | 新目录已校验，当前桌面与启动选择未变。可暂停或继续下一步 |
| 暂存传输中断 | 保持原访客运行，在同一新包目录，沿用设备、状态目录和参数重跑刚才的 `upgrade` 命令 |

## 3. 保存工作，试启动，再确认

**先保存工作。** 下列命令会正常关闭绑定的 macOS，暂时停用旧启动项，按需更新盘内插件，再启动新版本。

```bash
python3 -B yudi.py apply --state "$state" --shutdown-guest
```

访客已关机且模块已退出时，可省略 `--shutdown-guest`。需要稍后启动时加 `--no-start`，届时运行 `python3 -B yudi.py start --state "$state"`。

看到 `YUDI_SHARED_FRAME` 后解锁，移动并关闭 Finder 窗口，确认桌面重绘。如果桌面晚于回执超时才显示，用 `python3 -B yudi.py status --state "$state"` 补取本次回执。**确认交互正常后**再设为默认。

```bash
python3 -B yudi.py confirm --state "$state" --confirmed-desktop
```

## 4. 出现问题时回退

试启动失败或刚确认后需要撤回时，先保存工作。若已出现 `YUDI_ROLLBACK_RESTORED`，无需再次回退。否则在同一个新包目录执行下列命令。

```bash
python3 -B yudi.py rollback --state "$state" --shutdown-guest
```

工具会核验旧版本，按需重装旧插件，恢复原默认选择，再启动升级前实际运行的版本。加 `--no-start` 可在恢复后保持关机。

**关机回执缺失、写盘中断、设备掉线或版本冲突时先停下。** 查看 `$state/session.json`、平板上的 `工作盘路径.yudi/setup-*.log` 和 `工作盘路径.yudi/visible-ab/`。写盘状态不明时，切勿重新安装、删除待确认标记或强制卸载模块。

## 单独更新启动模块和 Anland

以下两项独立更新，运行组件回退不会撤销这些操作。

- **启动模块**　已有项目原版模块时运行 `python3 -B yudi.py module-update`。首次安装用 `module`。若管理器提示重启 Android，先正常关闭 macOS。
- **Anland**　关闭访客，准备 JDK、`apksigner` 和 `aapt`。在新包目录使用**首次签名时的状态目录**执行下列命令。

```bash
python3 -B yudi.py app-update --state "$HOME/.local/share/yudi-kit/current"
```

工具核对包名和证书，保存原 APK 后覆盖安装。缺少原密钥、证书不同、拆分 APK 或 `yudisafefence` 变体会停止更新。Android 可能拒绝降级。

## 维护者发布

在目标提交完成 **Build yudi installation kit** 并确认实机适用后，再推送指向该提交的标签。正式版示例为 `runtime-v1.2.3`，旧套件预发布示例为 `runtime-v1.2.3-beta.1`。B13 使用 `runtime-v1.2.3-b13.1` 这类预发布标签。发布流程按提交和套件选择成功记录并核对索引中的 `graphics`。找不到匹配记录会停止。示例标签仅用于说明命名。

**Publish yudi runtime** 从同仓库、同提交的成功构建取得 `yudi-release-assets`，核对 26B123 清单和摘要，发布整包、启动模块、八个组件组和 JSON 清单。产物过期时先重新构建。请勿发布私有状态、配套 ZIP 或磁盘。
