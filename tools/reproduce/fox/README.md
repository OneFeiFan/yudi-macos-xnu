# 在本机独立重建 yudi 的 OrangeFox 16

目标是 2026 年 12 月 28 日原恢复分区的 `recovery.img`。本入口只产出恢复镜像，保留菜单、触控、扫描和用户确认的文件助手。它不选择运行包，不安装镜像，不依赖 macOS 工作盘，也没有连接设备的步骤。原生桌面的临时菜单挂载属于随后独立的部署步骤。

带系统选择页的橙狐在本轮生成的原版镜像上应用设备仓 `macos/choice/repack.py`，并按[独占构建说明](../../boot-menu/memory/exclusive/README.md#带系统选择页的橙狐)生成配套内核和运行包。原版镜像中的显示辅助程序固定从主仓 `0938318c` 的源码编译，桌面使用所选运行包内的新版程序。

## 源码与工具

- 使用 Linux x86_64、非 root 用户、Git、GNU tar、OverlayFS、可用的非特权用户及挂载命名空间。构建目录放在 Linux 原生文件系统，保留 24 GiB 以上空间。工具包括 AArch64 GCC 11.4.0、对应的交叉 libc 开发包与 binutils、libdrm 头文件、OpenSSL、dpkg-deb、Clang / LLD / llvm-nm 21.1.8、GNU patch 和 Python 3.11。使用原 OrangeFox 16 分支的 Android 编译环境及自带 Ninja 和 Clang。
- `FOX16` 是已同步的 OrangeFox 16 源码根目录。原工程的三个 Git 项目要含有 recovery `0f7831d3`、设备树 `ea948e19`、vold `953de960`。另外 414 个工程见 [fox16.refs](../../boot-menu/fox16.refs)。在同步完成的干净工程中构建，避免额外的未跟踪文件。脚本不重置外部工程。对可隔离的已跟踪改动，用固定版本文件作只读覆盖。
- `DEVICE` 是配套的 yudi 设备仓根目录。需要 `macos/{REVISIONS,fox16.refs,versions.json,modules.sha256,ramdisk.sha256,patches,ramdisk}`。0002、0004、0005、0007 先应用到固定的 recovery，0006 应用到 vold。设备仓 `0008-standalone-recovery.patch` 已包含其余 19 处文件差异，不能再叠加分阶段菜单补丁。
- 此仓提供输入恢复与笔重新绑定、Wi-Fi 扫描、文件选择及首次领取、传输助手和 AppKit 前台确认应用的源码。其中前台确认应用和扫描入口来自此仓 `c41dace20482c38afbd84af006dd19f6cf226a50` 的 `tools/boot-menu/wifi`。应用只用于生成镜像中既有的六项文件归档。构建不运行它，不接受外来成品应用。

## 本机依赖

将下列项目放在 `PRIVATE` 下，默认使用此仓未跟踪的 `private/native-26B123`。这些内容不随 Git 提交。

| 路径 | 用途 |
| --- | --- |
| `tools/python/bin/python3` | Linux Python 3.11.18 |
| `MacOSX26.1.sdk` | 用户自行提供的本地开发 SDK。仅由归档内应用的编译器读取 |
| `wifi/network` | ARM64 加载器及 libc。SHA-256 与设备仓 `macos/ramdisk.sha256` 对应的两项一致 |
| `wifi/deps` | Ubuntu noble arm64 的 libssl3t64 和 libssl-dev 3.0.13-0ubuntu3.18。文件名与摘要见 [依赖表](../../boot-menu/wifi/ubuntu-arm64.sha256) |
| `fox` | 仅含 [211 项文本](recipe.sha256) 的独立 gzip 文件和同一清单。逐项解压后校验。保留本机生成器信息，不公开构图数据 |

配方是固定项目的 Soong / Kati 文本，包含 14 个 Ninja 文件、191 个 Soong 文本输入和 6 个构图变量文件。源文件编译、生成器、链接与打包仍由 Ninja 执行。没有沿用目标文件、编译出的库、旧的恢复镜像、安装器、运行包、图形服务、Soong 缓存、增量日志或原产品目录。普通 Android 工具链、设备树自带的厂商文件和 Ubuntu 基础库仍按原有来源提供。实际编译路径在进程内重建，原有 `/home` 被空白 tmpfs 遮蔽，旧路径可以完全不存在。构建规则补上了 `tzdata_twrp` 安装命令读取时区数据的隐含依赖，避免并行构建时先复制后生成。

## 构建与核对

从集成仓库根目录执行。准备一个全新、名称不含空格的输出路径。以下示例适用于本机的两个并列工程。

~~~bash
set -eu
FOX16=/home/test/projects/yudi-orangefox/orangefox_16
DEVICE=/home/test/projects/yudi-orangefox/device-yudi-native
PRIVATE="$PWD/private/native-26B123"
WORK="$PWD/out/new-fox"
YUDI_FOX_JOBS=12 bash tools/reproduce/fox/build.sh "$FOX16" "$DEVICE" "$PRIVATE" "$WORK"
sha256sum "$WORK/recovery.img"
~~~

也可分阶段执行，使用相同参数和路径。准备结束后会记录本轮文件摘要，可继续因系统资源不足而中断的本轮 Ninja。切换源码、输入或编译规则时另起新目录。

~~~bash
export YUDI_FOX_DEVICE="$DEVICE" YUDI_FOX_PRIVATE="$PRIVATE"
bash tools/boot-menu/build-recovery.sh prepare-idle "$FOX16" "$WORK"
bash tools/boot-menu/build-recovery.sh build "$FOX16" "$WORK"
bash tools/boot-menu/build-recovery.sh verify "$FOX16" "$WORK"
~~~

`prepare` 与 `prepare-idle` 指向同一个实装配置。旧的分步装配与旧运行包导出不在此入口的职责内。Ninja 默认四线程，可按资源设置 `YUDI_FOX_JOBS`。内存紧张时由调用方使用独立 cgroup 限额。

[主题准备](theme.py) 按固定版 `libfoxui_defaults.go` 的配置复制图形资源。编译时使用固定的 JDK 21 和产品名 `twrp_yudi`。`/tmp` 在编译命名空间中独立，厂商脚本只读取本轮提供的版本字符串。无需另生成刷机 ZIP。

实装保留了厂商脚本在更新菜单前写入的两份历史目录索引，不宜用于判断当前版本。打包时用原日期、UUID 和 [文件遍历次序](inventory-order.txt) 重建这些元数据。次序表由原有 4412 行路径清单按 Unicode 码点排序，再记录每行在有序表内的下标得到。历史索引比成品少后续增加的 10 个条目，包含 6 条已替换文件的原始摘要字符串。其余 4020 条摘要从本轮产物计算。6 条旧摘要只用于保留原索引内容。实装文件按设备仓库中的 `macos/ramdisk.sha256` 单独逐个核对，并对整个 ramdisk 和恢复镜像进行完整校验。

最终的 [打包器](pack.py) 只从新编出的 Android 产品树取基础目录，补齐当前 18 项内容，按原策略保留文件权限和所有链接。核对未压缩 ramdisk 的 SHA-256 `98a3a8fbb5a99c19529ea9438a4642ccada7c26057c6cbc0d1e586cf1e6f885d`。沿用原设备树 Android v4 无内核布局、上游公开的 AVB 测试密钥、盐和回滚索引。验证 AVB、镜像头、100 MiB 镜像长度和全文件 SHA-256 `47e839093de659b9e2403761fc5ac9b20f38c9493be103ea71863107d83fa98b` 后，才写出 `$WORK/recovery.img`。中间产品目录内仅有 Android 构建阶段的产物，不能替代该文件。内容校验不表示设备启动或用户操作验收通过。

## 更新编译配方

[配方提取程序](recipe.py) 使用 Android 自带 Ninja 的 `-t graph` 与 `-t inputs` 选取 `adbd recoveryimage` 所需规则。同版参考图有 47,989 个不同文件节点、18,350 个外部输入。规则筛选前后均校验这两组名称。Soong 原始文本还要匹配文件名中的内容摘要。代码只接受明确列出的文本文件，拒绝额外项、二进制和符号链接。

从原始 Android 工程重建整张 Soong 图需要更高内存。仅在需要刷新配方时，在原构建环境中使用以下独立入口。构建主机名、用户、时间、目录布局和工具链都影响文本摘要。私有主机名保存在原 `soong/build_hostname.txt` 的配置记录中，默认使用本机主机名。使用原主机以外的机器时，通过 `BUILD_HOSTNAME` 提供相同记录。命令将候选文本放到新的 `$GRAPH/new-recipe`，逐一比较锁定值，不改已验配方。新环境生成的差异需单独审阅。

~~~bash
GRAPH="$PWD/out/new-fox-graph"
bash tools/reproduce/fox/configure.sh "$FOX16" "$DEVICE" "$GRAPH"
FRESH="$GRAPH/private"
mkdir "$FRESH"
for name in tools wifi MacOSX26.1.sdk
do
    ln -s "$PRIVATE/$name" "$FRESH/$name"
done
ln -s "$GRAPH/new-recipe" "$FRESH/fox"
YUDI_FOX_JOBS=12 bash tools/reproduce/fox/build.sh "$FOX16" "$DEVICE" "$FRESH" "$WORK"
~~~

本轮从源码重新构图，节点和外部输入均匹配。本机 Soong 将 Go 单包编译并发写为 `-c 8`。提取时只有将这一行恢复为 `-c 2` 后整个文件恰好匹配原摘要才会接受变化，其他差异仍由整表比较报告。211 项文本匹配后，使用本轮配方从空产品树编译，镜像通过上述校验。Ninja 的 `-j12` 独立于这个 Go 参数。
