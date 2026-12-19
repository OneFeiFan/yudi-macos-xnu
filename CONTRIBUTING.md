# 参与 Yudi macOS

欢迎提交文档修正、可复现的问题和代码改动。开始前可查阅[实机记录](docs/DEVICE-20261212.md)、[内核对照表](docs/KERNEL.md)和[已有问题](https://github.com/OneFeiFan/yudi-macos-xnu/issues)。

## 报告问题

在 [Issues](https://github.com/OneFeiFan/yudi-macos-xnu/issues/new) 中用一句话说明在哪一步遇到了什么问题。按需提供以下信息。

- **环境**　平板型号、内存、Android 版本、FKI 版本及 macOS 构建号。注明系统盘来源是全新制盘还是冷备份。
- **版本**　Actions 运行链接或 `REVISIONS.json` 中的 `installer` 提交号。安装问题请附电脑系统和 Python 版本。
- **复现**　最短操作步骤、预期结果、实际结果。附首条报错和前后几行日志，显示问题可附裁剪后的截图。

请先遮盖序列号、账户、令牌和个人路径。不要上传磁盘、固件、签名密钥、`identity/`、`session.json` 或完整设备日志。

## 提交改动

1. 从 `main` 创建分支，每个 PR 聚焦一个问题。修改上游代码时注明来源、版本和本地差异，保留许可证及版权声明。
2. 按[构建指南](docs/BUILD-RUNTIME.md)检查受影响的组件。文档改动检查链接和命令即可。若改动安装包说明，记得 `docs/DEVICE-KIT.md` 和 `docs/UPGRADE.md` 也会随包分发。
3. 在 PR 里写清改动原因、验证方法、结果和未覆盖范围。区分编译通过、离线检查和实机结果，涉及写盘或升级时说明如何恢复。
4. 阶段交付前按[源码归档与恢复](docs/SOURCE-RELEASE.md)核对输入、实测配套和私有备份，从导出的源码包验证构建。

Android 启动镜像与内核源码由[独立内核仓库](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max)维护。本仓库负责配套模块、访客驱动、显示组件和安装工具。
