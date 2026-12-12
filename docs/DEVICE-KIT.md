# yudi 设备组件包

打开 GitHub Actions 中的 **Build yudi device kit**，选定成功的提交，下载 **yudi-device-kit** 并解压。无需在电脑安装 Rust、Android NDK、Xcode 或编译图形组件。候选工作流只在对应分支上构建。在自己的复刻仓库中启用 Actions，选含该工作流的分支为默认分支后即可手动运行。

在解压根目录用 Linux 或 WSL 执行 `sha256sum -c SHA256SUMS`。保存 `SOURCE-REVISION` 和 `BUILD-URL` 以便复现。同一目录只解一个版本。

| 路径 | 用途 |
| --- | --- |
| host/yudi-host-runtime-linux-arm64.tar.gz | Android 侧 glibc 运行时、渲染器、桥和启动模板 |
| guest/release/ | 与 arm64e Metal 插件配套的离线载荷、校验清单和安装工具 |
| guest/XnuCpuMetal-arm64e.bundle.tar.gz | 上述载荷内插件的独立归档，排障用，无需再安装一次 |
| components/ | Magisk 手动入口和 Anland 守护进程 |
| anland/ | 未签名 APK，已有兼容客户端时保留原应用。首次安装须由使用者签名并保管更新密钥 |

本包不含 macOS 系统盘、个人密钥、Android boot、内核模块或访客 KC。单独下载本包还不能在空白设备启动。仅适用于 yudi 配套环境。不要直接运行归档里的历史启动模板或将示例盘路径用作自己的目标。安装前另建工作盘，保留原盘与配置。
