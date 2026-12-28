# 从干净源码装配独立启动包

本页说明[早期候选](REC-SESSION-SAFE.md)及复用工作盘的私有组件包。后续实装和增量构建见[独立桌面合装与内存回收](REC-JOINT-DAY.md)。装配过程不连接平板。

| 输入 | 来源 |
| --- | --- |
| 安装器的 165 个文件 | 源码树中的原文件，按[清单](../tools/boot-menu/rebuild/layout.json)核对内容和输出权限 |
| 20 个生成文件 | [16 项衍生件](REC-DERIVED.md)、访客安装脚本、文件传输脚本、无线自动启动和连接脚本 |
| 109 个安装器配套件 | 已构建的主机、驱动、插件、运行库及许可、发行元数据等。包含已应用配套补丁的 4 个外部 KC 工具脚本 |
| 53 个额外输入 | 匹配的固件、各阶段内核集合、输入桥、橙狐镜像和菜单投影、无线、供电及桌面应用 |
| 工作盘身份 | 由已成功启动的本机安装记录校验后单独保存。绑定路径、文件身份、卷及使用者，无法直接给另一张工作盘使用 |

**范围**　可以在没有原安装目录、旧运行包和磁盘镜像的环境中重新生成安装器并装配运行包。内核、REC 和应用仍需预先构建。首次收集要用原有配套和成功启动记录。源码导出只含生成器及清单，不能自行提供固件、设备身份和二进制依赖。发行元数据的旧提交号仅标识基础发行件。

## 已有本机组件包

在干净源码根目录执行。已验证的环境为 Linux x86_64、Python 3.10、GNU 工具、patch、zstd、kmod、binutils 和 AArch64 交叉工具。将 `$CACHE` 设为私有组件目录，`$INDEX_SHA` 必须从收集时另存的可信记录取得。请为临时解包和重打包预留约 2 GiB。

```sh
umask 077
export PATH="/usr/sbin:/usr/bin:/bin:$PATH"
mkdir -p out
python3 -IB tools/boot-menu/rebuild/bundle.py build \
  --cache "$CACHE" --sha256 "$INDEX_SHA" --output out/joint
```

只使用新输出目录。成功后可在 `out/joint/build.json` 核对启动器、镜像、内核和运行包摘要。`image/` 是配套的橙狐及校验文件，`prepared/` 包含运行归档、选择记录和传输控制文件。未更改 Boot。运行包中的 `recovery.sh check` 只校验传输件，不能证明已在硬件上启动。装配或校验失败时不发布结果目录。

如需隔离历史目录，在只含公开清单的源码根下创建空 `out/`，另备一个空的私有目录 `$WORK`。以下命令依赖 bubblewrap 和可用的用户命名空间。

```sh
bwrap --die-with-parent --unshare-all --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib \
  --symlink usr/lib64 /lib64 --dev /dev --proc /proc --tmpfs /tmp \
  --ro-bind "$PWD" /src --ro-bind "$CACHE" /input --bind "$WORK" /work \
  --tmpfs /src/out --chdir /src --setenv HOME /tmp \
  --setenv PATH /usr/sbin:/usr/bin:/bin --setenv LANG C.UTF-8 \
  /usr/bin/python3 -IB tools/boot-menu/rebuild/bundle.py build \
  --cache /input --sha256 "$INDEX_SHA" --output /work/candidate
```

## 维护者首次收集

沿用原有安装器和固件校验。不要执行不明来源的安装器或用未验证的缓存。组件包只压缩，不加密，须与磁盘备份一样私密保存。禁止把组件包、工作盘、安装记录、含真实身份的输出及日志提交或上传到公开 CI。

- `$CANDIDATE` 指[候选装配器](../tools/boot-menu/session/kit.py)的产物，含 `installer/`、`image/`、`projection/`、`power/`。
- `$LOCAL` 取原配套中的 `firmware/`、`guest/`、`bridge/`、`pen/` 和 `scan/`。使用候选的新镜像，忽略原配套的旧镜像。
- `$STATE` 是已启动过桌面的原始安装状态目录。使用主仓的 `rec-local.py` 从旧安装回执及受校验的归档元数据取工作盘身份。归档本身不会打入缓存。
- `$STATION` 含无线站点的 `kc.bin` 和 `route.json`，`$DESKTOP` 含[启动修复](REC-WIFI-INIT.md)的 `kc.bin` 和 `menu.json`。`$CLIENT` 含 `YudiWiFiConfirm.app`、`build.json` 和 `ui.json`。

```sh
umask 077
python3 -IB tools/boot-menu/rebuild/bundle.py collect \
  --installer "$CANDIDATE/installer" --state "$STATE" --local "$LOCAL" \
  --image "$CANDIDATE/image" --projection "$CANDIDATE/projection" \
  --power "$CANDIDATE/power" --station "$STATION" --desktop "$DESKTOP" \
  --client "$CLIENT" --output "$CACHE"
```

保存命令输出的私有索引摘要。缓存仅含 `components.zst` 和 `index.json`。7 份分阶段 KC 按相邻顺序压缩，每份单独核对。读取时只使用源码清单指定的路径，检查总输入、各文件长度与摘要、尾部数据，随后调用原版安装器的 `--rec-local`、全核及内存配对检查。工作盘改变后必须重新核对并收集。

### 对齐既有归档

默认将新归档的 gzip 和 tar 时间归零并重新生成传输校验。若要与已知良好装配逐字节对照，在首次收集时追加 `--reference "$ARCHIVE" "$ARCHIVE_SHA"`。缓存只增记时间表及目标摘要。重建从新安装器的输出读取每个成员，恢复原记录的时间；最终归档摘要必须完全相同。不同 Python 或 zlib 版本可能改变压缩字节。不要通过替换摘要强行通过。

本机从 162 个文件共 848,292,845 字节生成 170,375,496 字节的私有压缩流。在隔离的干净源码目录复现安装器清单 `d178b5f6`、启动器 `b87b688d`、运行归档 `22b54165`，含 80 个运行文件。核对橙狐 `68ed03c7`、桌面 KC `e062e4ff`。保留已装配套及[恢复说明](REC-RESTORE-SAFETY.md)。[发送时保存](REC-FILE-WORKDAY.md)和[唤醒首笔](REC-INPUT-DAY.md)是另行产生的候选，不在这份固定归档内。
