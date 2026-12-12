# 接入 Magisk 手动启动

> **当前 Actions 候选**请先读[免编译安装包指南](DEVICE-KIT.md)。下文的早期构建记录可能引用专用路径、旧版固件和启动参数，请勿与当前安装包混用。以包内的启动模板、摘要及安装事务为准。

先按 [平板安装手册](INSTALL.md) 装好匹配的 Android FKI 内核、yudi 运行包、已签名 Anland APK 和 Launcher 模块。Magisk 的「操作」按钮通过已准备的设备启动器启动 macOS。

当前 ad hoc 签名的 Metal 插件依赖自编 XNU 的开发启动参数 `amfi_get_out_of_my_way=1 lp-sip0=0x802`。通用 `xnulinux-boot.sh` 默认含有等价设置，自定义启动器或临时诊断探针若重新指定 `BOOTARGS`，会整体替换默认值。`amfi_get_out_of_my_way=1` 会广泛放宽 AMFI 检查，只用于个人开发测试。生产加载方案还需完成专用签名和自有 trust cache。

## 1. 放入设备启动器

在电脑上把与该运行包配套的可执行启动脚本推送到设备。脚本应使用本设备的工作盘路径、APFS 卷标识、Anland socket 及配套组件。历史参考脚本内有针对当时设备的固定路径和卷标，请用当前运行包的入口。

```sh
adb push /path/to/matched-yudi-start.sh /data/local/tmp/yudi-start.sh
adb shell
su
```

进入设备的 root shell 后执行。已有安装时使用新的版本目录，并备份原来的 `active.conf`。

```sh
(
set -eu
umask 077
runtime=/data/adb/yudi-macos
revision=0.1.0-alpha.1
target="$runtime/releases/$revision"
mkdir -p "$runtime/releases"
mkdir "$target"
cp /data/local/tmp/yudi-start.sh "$target/start.sh"
chown 0:0 "$runtime" "$target" "$target/start.sh"
chmod 700 "$runtime" "$target" "$target/start.sh"
digest=$(sha256sum "$target/start.sh")
printf 'revision=%s\nlauncher_sha256=%s\n' "$revision" "${digest%% *}" > "$runtime/active.conf.new"
if [ -f "$runtime/active.conf" ]; then
  cp -p "$runtime/active.conf" "$runtime/active.conf.before-$revision"
fi
mv "$runtime/active.conf.new" "$runtime/active.conf"
chmod 600 "$runtime/active.conf"
sh /data/adb/modules/yudi.macos.launcher/launch.sh --check "$runtime"
)
```

新装的 Magisk 模块依 Magisk 提示重启后才会出现在上面的路径。校验成功时会打印 `Runtime release ... verified.`。更新时原有版本目录继续保留。

## 2. 手动启动

打开 Anland，确认已经进入就绪的显示界面。再进入 Magisk 模块卡，找到 **Yudi macOS Launcher**，点「操作」。模块检查设备代号、启动器版本和 SHA-256，再执行设备启动器。该模块入口已在 2026-12-09 实机验收：运行包从 `releases/<revision>/` 的 `bin/`、`lib/`、`share/` 启动（无 chroot），桌面走共享帧呈现（`source=shared`，`presented` 持续增长）。 [Magisk 官方模块指南](https://topjohnwu.github.io/Magisk/guides.html#magisk-modules)

如果只换启动版本，可以在访客正常关机后还原旧的 `active.conf` 和对应运行包。更换工作盘、刷 Android 内核和切换 Magisk 启动版本是三项独立操作。
