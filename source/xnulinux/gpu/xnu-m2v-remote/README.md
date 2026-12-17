# yudi 宿主渲染实验

**仅供离线开发。** 这份移植让两个 Linux 进程使用 yudi 的 M2V 接口交付命令。现有 macOS 插件、实机启动配置和共享单拷贝上屏路径保持原样。此目录不参与正式套件打包。

## 本轮能验证什么

```text
对照进程 ─────────────────────────────────→ yudi M2V → Vulkan
测试进程 → 批量命令 → 本机 socketpair → 宿主进程 → yudi M2V → Vulkan
```

两条路径共用同一份宿主库和 Vulkan 驱动。客户端持有对象编号，宿主进程创建真实的 Vulkan 资源。命令可以累积发送，需要返回值时才等待答复。两端只接受启动程序传入的本地流套接字。没有 TCP 监听器，也不会自动切换到实机驱动。

[上游源码](https://github.com/AFK-surf/xnulinux/tree/1a2a246e2b3532a83367b806c4cf48b8d95aa765/gpu/xnu-m2v-remote) 的命令编解码、对象表、页差分、读回、完成状态和测试源按 GPL-2.0-or-later 移植。保留原文件的 SPDX 标识及 [xnulinux 版权说明](../../LICENSE)。来源和验证范围见[本次清单](../../../../manifests/host-m2v-20261217.json)。

## 在 Linux 复现

需要 Bash、Python 3.10 或更新版本、Git、GCC、binutils、Rust nightly-2026-11-24、Vulkan loader 和可用的 Vulkan ICD。在仓库根目录运行。下例使用 Ubuntu 的 Mesa 软件 Vulkan，按系统实际安装位置选择 ICD 文件。

```sh
r=source/xnulinux/gpu/xnu-m2v-remote
work=$(mktemp -d)
icd=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json

bash "$r/build-host.sh" "$work/host"
bash "$r/build.sh" "$work/pair" "$work/host/target/debug"
python3 "$r/check-abi.py" "$work/pair"
python3 "$r/check-pair.py" "$work/pair" "$icd"
```

- 已有 steelbrain/metal2vulkan Git 仓库时，可把仓库目录作为 `build-host.sh` 的第二个参数。脚本只导出固定提交，叠加当前 yudi 源码及 0006 至 0008 补丁。依赖已缓存时还可设置 `CARGO_NET_OFFLINE=true`。Linux 使用随仓库锁定的 crates.io ash，不套用访客的 arm64e 构建设置。
- 仅检查命令接口时，执行 `bash "$r/build.sh" "$work/pair"` 和 `check-abi.py` 即可。若设置 `CC=aarch64-linux-gnu-gcc`，只生成 Linux ARM64 的客户端、用例和服务端目标文件。跨架构产物不能直接用本机 Python 加载。
- `t2.c`、`t3.c` 是保留的上游扩展用例，执行还需要由 `t2.metal` 编出的库。本轮的 `bgra.c` 只清屏和复制缓冲，不需要 Apple SDK。它覆盖普通渲染编码器和带目标尺寸的编码器，未覆盖着色器编译、真实窗口或 WebKit。

## 已有结果与边界

2026-12-17 在 WSL x86_64 上使用真实 yudi M2V 和 Mesa llvmpipe。接口声明 179 项，客户端导出逐项匹配。上游 v7 被拒绝。两条路径都在等待调度和完成后正确读到 67 × 41 的红、蓝两帧。逐像素检查通过，每行额外 12 字节未改变。另在录制后改写源缓冲，提交前释放源句柄并分配另一块缓冲，目标的 16,448 字节与预期相同。

**仍未实现的部分**

- 客户端暂时使用上游的页差分和显式读回。这能核对像素，不能证明共享单拷贝。下一步需要跨系统可共享的表面、访问代次和最后读者释放。
- `local_context.inc` 对依赖访客地址和回调的接口明确拒绝并释放上下文。当前只接受普通缓冲和显式等待。六个上下文入口的拒绝处理已验证，不能据此宣称支持 IOSurface 导入、异步完成回调或故障后的外部存储保留。
- 只允许同一构建的可信测试进程使用此协议。上游对象编号会复用，服务端没有完整的对象类型和代次检查。上游对完成时读回的缓冲数也有上限。禁止把它用作对外服务。
- 尚未连接 macOS XnuCpuMetal、Android 宿主、Turnip / KGSL 或显示桥。三项独立的 scanout 导出也不在本轮 179 项接口范围内。没有新的平板性能或稳定性结论。
