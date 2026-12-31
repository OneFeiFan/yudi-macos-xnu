# macOS 27.2 基础盘源码与输入

本目录保存 26B123 的原始分层清单、解码器与格式检查。主仓的[制盘说明](../../../docs/BUILD-IMAGE.md)和[装配入口](../../../tools/assemble_image.py)给出了本轮使用的命令。`vendor/macos27` 提供对应的打包输入。

- [分层数据](data/layers.tsv)锁定 66 层。ASIF 转换时要补齐末物理块在逻辑地址中的短读。
- [校验值](data/expected.env)只适用于原始 ASIF 与未写入的 `disk.raw`。需要排查格式时可使用[分层与磁盘格式说明](docs/RUNBOOK.md)。
- [隔离制盘工具](../../../tools/prepare_preboot.py)从新盘自身展开 Preboot。首次安装在[访客单用户模式](../../../tools/gpu-native/launch/README.md#从-66-层盘首次启动)执行。不会在宿主内核加载 APFS 写入模块，也无需从旧盘拷贝服务。
