# 预览版源代码

| 目录 | 来源与内容 |
|---|---|
| `xnulinux/` | 本地工作树基于 `06bc2719c944a4f3326719a894dda3cfbdbfbb44`，本地提交 `c6cfc25d8db169ca41dc5fd8434fa3dee715016f`，包括当前工作树中的跟踪文件修改和精选未跟踪的设备配置。 |
| `yudi-integration/` | 本地整合代码以 `aa2b47b46b6250f9374db582da3d74e1202b3f42` 为参考，包含本地启动、桥接、宿主及镜像工具源码。 |
| `anland/` | 以公开 Anland 提交 `c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d` 为基底的本地策略和 Android consumer fence 补丁。 |
| `graphics/` | 用于图形私有命令、BGRA 导入、普通页组路径的构建源码和补丁，以及供核对的宿主 DMA-BUF 代码。 |

项目源文件保留许可证和作者信息。公共快照排除实际镜像、固件、SDK、生成的 ELF/Mach-O、缓存和个人配置。部分历史脚本保留 `/path/to/yudi-workspace` 占位以标明需要移植的路径。运行中的确切组件散列、可重建范围和仍待映射的部分见 [源码清单](../docs/SOURCE-MANIFEST.md)。
