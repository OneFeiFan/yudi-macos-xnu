# 预览版源代码

| 目录 | 来源与内容 |
|---|---|
| `xnulinux/` | 本地工作树基于 `06bc2719c944a4f3326719a894dda3cfbdbfbb44`，本地提交 `c6cfc25d8db169ca41dc5fd8434fa3dee715016f`，包括当前工作树中的跟踪文件修改和精选未跟踪的设备配置。 |
| `yudi-integration/` | 以 `aa2b47b46b6250f9374db582da3d74e1202b3f42` 为参考，保留诊断、镜像工具及上游来源说明。 |
| [Anland 共用协议](../vendor/anland/common/) | REC 显示、输入和音频使用的协议与套接字工具，来源见 [SOURCE.md](../vendor/anland/SOURCE.md)。 |
| `graphics/` | 用于图形私有命令、BGRA 导入、普通页组路径的构建源码和补丁，以及供核对的宿主 DMA-BUF 代码。 |

项目源文件保留许可证和作者信息。公共快照排除实际镜像、固件、SDK、生成的 ELF/Mach-O、缓存和个人配置。部分历史脚本保留 `/path/to/yudi-workspace` 占位以标明需要移植的路径。运行中的确切组件散列、可重建范围和仍待映射的部分见 [源码清单](../docs/SOURCE-MANIFEST.md)。
