# Magisk 手动操作入口

Magisk 的模块卡使用 `module.prop` 显示版本，点击「操作」会运行 `action.sh`。这个入口面向已经准备好运行目录的 yudi。启动前会核对设备、当前活动版本和启动脚本 SHA-256。 [Magisk 官方开发指南](https://topjohnwu.github.io/Magisk/guides.html#magisk-modules)

由设备管理员准备 root 私有目录：

```text
/data/adb/yudi-macos/                 0700
├── active.conf                     0600
└── releases/
    └── 0.1.0-alpha.1/              0700
        ├── start.sh                0600 或 0700
        └── 该版本启动所需的私有配置与链接
```

`active.conf` 只读取下列字段。启动脚本的校验值用 `sha256sum start.sh` 获取。

```ini
revision=0.1.0-alpha.1
launcher_sha256=在设备上填入64位小写摘要
```

`start.sh` 是现有运行时的适配入口。它应先让 Android Anland 界面和 Surface 就绪，再把唯一的会话标识和 `desktop` 交给原启动器。启动器负责宿主 chroot 和显示桥的启动顺序。设备路径、镜像路径和网络选项在私有运行配方中维护，凭据不进入模块。

先用 `sh launch.sh --check /data/adb/yudi-macos` 验证。组件仓库的本地测试覆盖配置校验和哈希篡改拒绝，实机 Magisk 卡片启动仍待验。

更新时先在新版本目录准备并校验所有组件，然后原子替换 `active.conf`。保留上一份配置和版本目录，恢复时切回原选择。用户系统盘由镜像工具和私有备份管理。
