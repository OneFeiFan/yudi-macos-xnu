# 资产清单（开源范围）

现有集成工具包含 [诊断脚本](../diagnostics/) 和 [macOS 镜像工具](../macos27/README.md)。实际分发内容见[源码清单](../../../manifests/source-inputs.json)，许可以 [LICENSE](../LICENSE) 和源文件标识为准。

## 最初导入时的来源与许可

下表保留来源映射。早期 Android 启动、图形和跑分目录已经退出当前方案。

| 目录 | 来源 | 许可 | 说明 |
|---|---|---|---|
| `host/vgpu_daemon/` | 本项目 | GPL-2.0-only | `vgpu_daemon.c`、`xnudrm_proto.h`、守护/启动脚本 |
| `host/virglrenderer/` | 本项目 | MIT | virglrenderer 1.3.0 的 xnudrm 补丁脚本与构建脚本 |
| `host/boot/` | 本项目 | MIT | FDT CMA 扩容、boot cmdline 补丁、payload 构建 |
| `tools/` | 本项目 | MIT | 控制台注入、网络修复、会话管理 |
| `bench/` | 本项目 | MIT | macOS 侧 Vulkan 基准源码与构建脚本 |
| `anland/` | 本项目 | GPL-3.0 | macOS→Anland 显示桥、会话启动器 |
| `macos27/` | 本项目 | MIT | tart OCI 66 层 → ASIF → 50 GB raw；校验、Preboot cryptex 展开、Data 卷准备（不含镜像二进制） |
| `docs/` | 本项目 | MIT | 架构、复现、跑分、运维记录 |

## 排除项及原因

| 资产 | 原因 |
|---|---|
| `kc.bin`（Apple 内核缓存）、Apple SDK（MacOSX SDK） | Apple 许可，不可再分发 |
| `boot_a.img` / `vendor_boot_*.img` / `dtbo_a.img` | 小米固件，不可再分发；仓库只提供**修改脚本** |
| `payload.img`（含 Apple 二进制） | 同上 |
| `Geekbench-*.zip` | 闭源商业软件 |
| macOS 磁盘镜像（`mac2.img`，47 GB） | Apple 系统镜像 + 用户数据 |
| macOS tart 层 blob、工具链生成的 `asif.img` / `disk*.raw` | Apple 系统镜像，体积大；工具链只提供复现脚本与元数据 |
| `libvulkan_virtio.dylib`、`venus-compute`、Mesa 发行包、Anland APK/daemon、kwin/xwayland deb | 第三方构建产物；由各自构建脚本或上游发布获取 |
| 本机路径、账号、令牌 | 脱敏；提交前做密钥扫描 |

## 导入时脱敏规则

- 去掉机器/设备序列号、本机用户名路径（`/home/test` 可保留为中性路径，或改为 `$HOME`）
- 不包含任何令牌、密码、私有 URL
- 公开的技术记录只使用经脱敏的路径与设备信息
