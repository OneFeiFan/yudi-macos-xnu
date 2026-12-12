# 用 KernelSU 或 Magisk 手动启动已验收的工作盘

模块保留手动启动入口。0.2.0-alpha.1 增加 KernelSU WebUI，打开模块页点击「检查更新」即可查看适用于 26B123 的运行包。勾选「包含预发布版」可以查看测试渠道。下载、试启动、确认和回退请按[原地升级说明](UPGRADE.md)在电脑操作。模块不会自动切换工作盘或写入 Android 启动分区。

> 先按[安装包指南](DEVICE-KIT.md)完成独立安装。只有新盘已经进入可交互桌面、共享帧连续增长、原盘与回滚版本均已保留，才切换默认版本。若出现[登录程序加载失败](CI-20261212.md#独立盘首次启动)，停在检查步骤。

新版安装包支持 [module、select 和 restore](DEVICE-KIT.md#自动安装入口)，自动处理下方安装、配置校验和恢复。启动依旧由用户点击模块的操作按钮。可在新工作盘装配时选择用户态 IPv4 网络，默认不开启。

在使用 KernelSU 的 yudi 上，`yudi.py module` 识别到了已经安装的同一版启动模块。现有访客运行期间，实际调用 KernelSU 的模块操作返回已有运行实例，没有启动旧盘。这个结果只覆盖重复启动保护，未覆盖从空闲状态点击冷启动。

## 1. 检查配套组件

- 在 Magisk 选择安装包中的 `components/yudi-macos-magisk.zip`，按应用提示完成安装。确认模块卡片显示 **Yudi macOS Launcher**。已安装配套版本时无需重复安装。
- 按[Anland 安装说明](INSTALL.md#3-安装-anland-并接入-magisk)使用对应的 APK。普通客户端和早期客户端的包名不同，必须与装配时的 `--consumer` 一致。
- 桌面通过 `/data/local/tmp/display_daemon.sock` 与客户端连接。该本地连接不依赖浏览器外网。访客的 `XnuEthernet` 对应宿主的 `xnu0`，默认不配置外网转发、DHCP 或 DNS。Safari 本地回环用例只验证了访客本机页面。

安装包中的 `prepare.py` 在电脑的临时目录用同包 `launch.sh --check` 检查候选配置，实际默认配置保持不变。设备暂存工具已把完整目录放在 `/data/adb/yudi-macos/releases/kit-…`。保留整个目录，无需单独上传另一个 `start.sh`。

在安装包指南的同一个 Bash 会话中，检查刚暂存的版本。不启动访客。

```bash
set -euo pipefail
: "${ANDROID_SERIAL:?}" "${work:?}"
dev=(adb -s "$ANDROID_SERIAL")
cfg="$work/prepared/candidate.conf"
rev=$(sed -n 's/^revision=//p' "$cfg")
sha=$(sed -n 's/^launcher_sha256=//p' "$cfg")
[[ $sha =~ ^[0-9a-f]{64}$ && "$rev" == "kit-${sha:0:16}" ]]
base=/data/adb/yudi-macos
launcher=/data/adb/modules/yudi.macos.launcher/launch.sh
"${dev[@]}" shell "su -c 'test -f $launcher && sh $base/releases/$rev/start.sh --check'"
```

## 2. 验收后选择新版本

先正常关闭访客。沿用上一步的终端和变量。下列操作只选择新版本，保留原来的配置副本。若仍有访客模块占用，请勿强行卸载。待设备正常维护重启后再选版本。

```bash
"${dev[@]}" shell "su -c 'sh -s -- $rev $sha'" <<'ANDROID'
set -eu
umask 077
r=/data/adb/yudi-macos
check=/data/adb/modules/yudi.macos.launcher/launch.sh
test ! -d /sys/module/xnu
test "$(readlink -f "$r")" = "$r"
test "$(stat -c '%u:%g:%a' "$r")" = 0:0:700
exec 9>"$r/.select.lock"
flock -n 0 <&9
target="$r/releases/$1"
test "$(readlink -f "$target")" = "$target"
test "$(stat -c '%u:%g:%a' "$target")" = 0:0:700
test "$(sha256sum "$target/start.sh" | cut -d' ' -f1)" = "$2"
sh "$target/start.sh" --check
slot=$(mktemp -d "$r/selection-XXXXXXXX")
if test -e "$r/active.conf" || test -L "$r/active.conf"; then
    sh "$check" --check "$r"
    cp -p "$r/active.conf" "$slot/before.conf"
    echo "Previous configuration saved in $slot/before.conf"
fi
printf 'revision=%s\nlauncher_sha256=%s\n' "$1" "$2" >"$slot/new.conf"
mv "$slot/new.conf" "$r/active.conf"
if ! sh "$check" --check "$r"; then
    mv "$r/active.conf" "$slot/rejected.conf"
    if test -f "$slot/before.conf"; then
        cp -p "$slot/before.conf" "$slot/restore.conf"
        mv "$slot/restore.conf" "$r/active.conf"
    fi
    exit 1
fi
ANDROID
```

## 3. 启动与恢复

在 Magisk 的 **Yudi macOS Launcher** 卡片点「操作」。模块会检查设备代号、启动器摘要和现有会话。启动器按绑定的包名打开 Anland。请以桌面交互和持续的共享帧为准，`Runtime release … verified` 仅说明配置检查通过。

需要恢复时，先正常关闭访客。进入平板的 Android root shell，将 `saved` 填为上一步打印的备份完整路径。旧版本目录、工作盘和对应的 keystore 要一起保留。

```sh
set -eu
umask 077
r=/data/adb/yudi-macos
: "${saved:?}"
test ! -d /sys/module/xnu
test "$(readlink -f "$saved")" = "$saved"
case "$saved" in "$r"/selection-????????/before.conf) ;; *) exit 1 ;; esac
test "$(stat -c '%u:%g:%a' "$saved")" = 0:0:600
exec 9>"$r/.select.lock"
flock -n 0 <&9
slot=$(mktemp -d "$r/selection-XXXXXXXX")
cp -p "$r/active.conf" "$slot/before.conf"
cp -p "$saved" "$slot/new.conf"
mv "$slot/new.conf" "$r/active.conf"
if ! sh /data/adb/modules/yudi.macos.launcher/launch.sh --check "$r"; then
    mv "$slot/before.conf" "$r/active.conf"
    exit 1
fi
```

首次安装之前没有默认配置时，不会生成旧版本备份。可在 Magisk 中停用模块，保留已暂存的文件。
