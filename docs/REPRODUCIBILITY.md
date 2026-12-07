# GitHub 构建与设备部署复现记录

本轮使用公开仓库的源码和 GitHub Actions 产物，磁盘复用已经从本地备份恢复的独立工作盘。基础盘的 OCI 下载与装配沿用[已有教程](BUILD-IMAGE.md)，本轮跳过下载。

| 环节 | 证据与当前结果 |
| --- | --- |
| Linux 启动守护进程和 Magisk 模块 | [公开组件 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47722337679) 成功，产物已下载。 |
| Anland APK | [对应源码的 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47672259937) 成功；用户仍需按安装教程签名。 |
| ARM64 宿主显示栈 | [宿主 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47722953394) 成功。归档已在电脑和平板核对 SHA-256，设备 chroot 中 daemon 和显示桥的动态库及重定位检查通过。 |
| macOS Metal 插件和 Turnip | [Metal Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47723555518) 已成功。四个 Mach-O 全部只含 arm64e，动态依赖只指向包内和系统路径，归档 SHA-256 已在电脑核对。首轮暴露的 Apple lipo 参数顺序已修正。 |
| Android 内核与三个宿主模块 | 内核仓库提供已匹配的实机 boot 下载，模块按[运行组件配方](BUILD-RUNTIME.md)构建。顶层 Actions 尚未构建完整内核与配套模块包。 |
| KC、信任缓存和启动配置 | 仍需与工作盘匹配的配套文件。现有安装教程明确要求用户准备这些文件，自动从基础盘生成全部配件的流程尚未完成验收。 |
| 设备运行环境 | 教程列出了 chroot 需求，现有历史启动脚本仍有固定目录。首次安装所需的 chroot 创建和通用设备启动器仍需补齐。 |

宿主归档 SHA-256 为 `9b8cf0e53ae88a0f71356d722046baa30e5a100e762898c0d779dfa9e8fdc542`，源码提交为 `4c8eeccca6776f64320a54f78c3f9e62937cb1ce`。本次使用既有 Debian chroot 核对动态链接，不能据此确认全新 Android 环境已经自动配好。

## 启动配置的配对

历史成功记录与恢复测试使用同一份 KC 和原厂静态 trust cache，启动器中的开发配置存在差异。旧记录验证了当时的整套开发配置。新包使用 ad hoc 签名；归档校验和签名格式验证只覆盖文件完整性，WindowServer 的实际加载仍以运行回执为准。安装时应原样暂存整个 bundle，设置 `root:wheel` 并严格核对签名，随后使用对应 KC 的启动配置。[上游插件安装前提](https://github.com/AFK-surf/xnulinux/blob/v2026.12.5/gpu/xnu-cpu-metal/README.md)

完整访客归档 SHA-256 为 `28cd709d398e70afc21476964e1f2804a8178246d812036af591809a9a3edffb`，对应源码提交 `519b3e23011da5f322a5b457ad7049c5d4243a2b`。组件下载入口见[GitHub Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions)。

## 实机部署结果

12 月 7 日 08:50（中国标准时间），完整 GitHub bundle 已安装到本地备份恢复的工作盘，归档 SHA-256、`root:wheel` 属主和 `codesign --verify --deep --strict` 均通过。进程映射确认加载的是本轮 GitHub 构建的四个 host 组件。08:50:35，WindowServer PID 413 加载插件时遭 Library Validation 拒绝，内核与同 PID 的 CFBundle 记录均指向平台进程映射非平台插件。新插件 UUID 为 `AC09693E-944C-3F05-954D-01B664FDC46D`，显示桥收到的共享内容帧为零。

这次验收沿用 12 月 7 日恢复启动配置；历史开发启动参数并未作为本次桌面通过的前提。联合采集已锁存这一首次异常。公开构建已产出宿主和访客图形组件，在这套恢复配置下仍无法启动到可见桌面。新用户从基础盘部署还需补齐 KC、信任与启动配置、chroot 和设备启动器的生成及安装步骤。
