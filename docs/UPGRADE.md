# 在原工作盘升级 yudi 运行组件

适用于小米 Pad 6 Max 14（yudi）、配套 FKI 5.10.272 和 macOS 27.2（26B123）。保留原盘和用户数据。可更新显示桥、图形守护进程、运行时加载的内核模块、访客 KC、配套文件、图形插件和网络组件。升级不会下载 macOS 系统盘、执行系统更新或刷写 Android 启动分区。

**试用前保留一份可用的冷备份。** 升级会共用同一块工作盘。组件回退不能撤销用户文件的变化，不能代替整盘备份。保留旧运行目录、两版电脑安装包和各自的状态目录。密钥和设备配套文件只保存在本机。

## 1. 取得安装包并检查版本

- 旧版没有 `updates.py` 或目前没有完整 Release 时，先从 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/actions/workflows/install-kit.yml) 选取目标提交的成功构建。下载并解压 **yudi-install-kit**，进入能看到 `yudi.py` 的目录，直接做第 2 步。电脑可用 Linux 或 WSL2，准备 Python 3.10 以上版本和 adb。无需克隆源码。
- 要在平板查版本，将同包的 `components/yudi-macos-magisk.zip` 交给支持 [WebUI 的 KernelSU 管理器](https://kernelsu.org/guide/module-webui.html)。已安装项目原始启动模块的设备也可在电脑运行 `python3 -B yudi.py module-update`。首次安装用 `module`。管理器要求重启 Android 时，先保存工作并正常关闭访客，重启后再打开原工作盘。
- 进入 **Yudi macOS Launcher → WebUI → 检查更新**。默认只列正式版，按需勾选预发布版。页面只在点击后请求 [GitHub 公开发布记录](https://github.com/OneFeiFan/yudi-macos-xnu/releases)，只读取最近 50 条，显示发布时间、提交号、整包体积和说明。旧版没有安装器提交号时，请手动核对版本。只有图形组件的旧发布会被跳过。普通 Magisk 若没有 WebUI 入口，可直接在电脑上操作，原来的「操作」按钮仍用于启动。
- WebUI 提供可复制的下载命令。已有新版安装器时，在**旧包**目录运行页面中的命令。下面的版本号仅为格式示例，使用实际存在的标签。

```bash
tag=runtime-v1.2.3
python3 -B updates.py fetch --tag "$tag" --output "../$tag"
cd "../$tag"
```

下载器对照 GitHub 资产摘要和项目文件清单，沿用本机内容一致的组件组，只为有变化的组下载 ZIP。全部校验通过才生成新目录。目录已存在、摘要缺失或校验失败时停止。下载结束不会执行下载的脚本。

## 2. 暂存差异，保持当前桌面运行

平板需已开启 USB 调试并允许 ADB 使用 root。先让**原安装包安装的 macOS** 运行。工具读取当前访客的盘路径和卷标识，核对版本、工作盘、启动器和旧文件摘要。手工拼装的目录、未知系统版本、过旧的启动器会被拒绝。正在运行的版本可以与模块默认选择不同。

在**新安装包**目录执行。每次升级使用一个新的私有状态目录，记录好路径。下例按新安装器的提交号命名。

```bash
rev=$(python3 -c 'import json; print(json.load(open("REVISIONS.json"))["installer"])')
state="$HOME/.local/share/yudi-kit/upgrade-$rev"
python3 -B yudi.py upgrade --state "$state"
```

已有匹配的本地配套 ZIP 时，可以在上面最后一条命令末尾加 `--firmware /完整路径/配套.zip --offline`。默认按新版组件自动准备配套文件，沿用旧版的 DNS 配置。指定 `--network-dns auto` 可以改用平板当前的 DNS。不要传 `--disk`。

- `YUDI_CHANGE` 列出访客写入需求、KC 和配套文件变化、复用文件数及传输字节数。未变的文件由平板从旧目录复制到新目录，仍需留出一套运行组件的空间。
- `YUDI_UPGRADE_READY` 表示新目录已校验，当前桌面和默认选择保持原样。此时可以直接暂缓升级。
- `YUDI_ALREADY_CURRENT` 表示绑定结果一致，直接结束。
- 仅在暂存传输中断时，保持同一设备、正在运行的旧版、安装包和参数，重跑同一条 `upgrade` 即可。已传完的目录会重新核验，未传完的小差异包会重新发送。

## 3. 保存工作，试启动，再确认

```bash
python3 -B yudi.py apply --state "$state" --shutdown-guest
```

该参数允许正常关闭**绑定的 macOS 访客**。工具等待关机回执，确认没有占用后暂时收起旧默认配置，防止误启动。载荷未变时跳过访客插件安装。载荷变化时才在原工作盘更新图形组件。命令随后启动候选版本并检查共享单拷贝帧。已正常停机且运行模块全部退出时可以省略 `--shutdown-guest`。若加 `--no-start`，稍后用 `python3 -B yudi.py start --state "$state"` 试启动。

**看到共享帧后，解锁并确认 Finder 能交互、窗口能重绘。** 若未收到首帧回执但桌面稍后就绪，运行 `python3 -B yudi.py status --state "$state"` 补取本次启动的回执。确认无误再执行下列命令，将候选设为默认。

```bash
python3 -B yudi.py confirm --state "$state" --confirmed-desktop
```

## 4. 出现问题时回退

在同一个新安装包目录、同一状态目录运行。适用于试启动失败、试用不满意或刚确认后需要撤回的情况。先保存工作。

```bash
python3 -B yudi.py rollback --state "$state" --shutdown-guest
```

回退先核验旧版本。若换过访客插件，会用旧版本配套载荷重新安装。随后恢复原默认配置，并启动升级前实际运行的版本。原来没有默认选择时仍不设默认。加 `--no-start` 可以只恢复配置。若启动失败且确认无访客和模块占用，安装器会尝试直接恢复。出现 `YUDI_ROLLBACK_RESTORED` 后不必再次回退。

**遇到关机回执丢失、访客安装中断、设备掉线或版本冲突时，先保留现场。** 查看 `$state/session.json` 中的阶段、工作盘旁的 `.yudi/setup-*.log` 和 `.yudi/visible-ab/`。不确定是否仍在写盘时不要重复执行安装、手工删除待确认标记或强制卸载模块。

## 单独更新启动模块和 Anland

启动模块与 Anland 各自独立，运行组件回退不会替换这两项。模块与安装包一致时会跳过，管理器已有待安装版本或本地模块内容未知时保留原件。后续版本亦可在管理器中手动选取 ZIP。

仅在需要更新普通版 Anland 时，完全关闭访客并保留首次安装的签名身份。在新包目录使用**首次安装时的状态目录**，需要 JDK、`apksigner` 和 `aapt`。

```bash
python3 -B yudi.py app-update --state "$HOME/.local/share/yudi-kit/current"
```

工具核对已安装包名和证书，保存原 APK 后交给 Android 覆盖安装。缺少原密钥、证书不同、拆分 APK 或使用 yudisafefence 变体时停止。不会卸载原应用或清数据。Android 可能拒绝降级，原 APK 备份不能保证直接降级。

## 维护者发布

在目标提交上完成 **Build yudi installation kit** 并确认实机适用后，再推送指向该提交的版本标签。正式版格式为 `runtime-v1.2.3`，预发布示例为 `runtime-v1.2.3-beta.1`。未推标签的分支提交不会向设备发布。

**Publish yudi runtime** 只取同仓库、同提交的成功构建。它核对 `yudi-release-assets` 内的 26B123 清单和组件摘要，先创建草稿，再发布整包、模块、八个组件组和 JSON 清单。缺少构建或产物过期时先为该提交重新构建。不要将任何本机安装状态、配套 ZIP 或磁盘放进发布包。
