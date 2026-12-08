# 通过 XnuDisk 安装访客图形 bundle

这份说明补齐从公开 GitHub Actions 产物到工作盘内
`/Library/GPUBundles/XnuCpuMetal.bundle` 的可重复安装流程。它修改 APFS
Data 卷，只应在停止访客后的可丢弃工作盘或已经备份的工作盘上执行。

如果希望全程不借助电脑、直接在平板上完成同一套事务安装，请使用
[在平板上安装访客图形 bundle](INSTALL-ON-DEVICE.md)：它消费 Actions 生成的
`yudi-payload.img` 和 `guest-install.sh`，与本文共用同一套哈希校验、备份和
回滚核验逻辑。

## 1. 准备产物、清单和回滚副本

从 `Build yudi Metal guest bundle (arm64e)` 下载
`yudi-guest-metal-arm64e`，并使用其中的：

- `XnuCpuMetal-arm64e.bundle.tar.gz`
- `SHA256SUMS`

`SHA256SUMS` 通常只列出归档本身的哈希。每个组件（主程序、`libxnu_m2v.dylib`、
`libvulkan.1.dylib` 等）的 SHA-256 必须从"归档哈希已核对"的同一次构建中提取计算，
并把归档哈希和组件哈希一起写进部署记录；不能沿用其他构建的组件哈希。

首次安装前必须保留当前访客 bundle。安装脚本在发现没有备份时，会把现有
`XnuCpuMetal.bundle` 在同一 APFS 卷内重命名为备份（不额外占用空间）；备份步骤
不可跳过，备份不可删除。不要把 50 GB 工作盘、KC、trust cache 或 Apple SDK
上传到公开仓库。

在 Linux/WSL 中把归档压成 4096 字节对齐的 hostdisk payload：

```sh
python3 tools/prepare-hostdisk-payload.py \
  --input /path/to/XnuCpuMetal-arm64e.bundle.tar.gz \
  --output /path/to/yudi-payload.img
```

记下命令输出的 `PAYLOAD_SHA256` 和 `PAYLOAD_BLOCKS`。不要继续使用未补齐的
gzip 大小计算 `dd count`。

## 2. 推送到平板

示例路径均可替换，但同一次安装必须保持一致：

```sh
adb shell mkdir -p /data/local/tmp/yudi-install
adb push /path/to/yudi-payload.img /data/local/tmp/yudi-install/payload.img
adb shell sha256sum /data/local/tmp/yudi-install/payload.img
adb shell stat -c %s /data/local/tmp/yudi-install/payload.img
```

输出必须与第 1 步的 `PAYLOAD_SHA256` 和 `PAYLOAD_BLOCKS × 4096` 一致。

## 3. 以单用户模式启动工作盘

只加载与 Android FKI 内核 ABI 匹配的 `yudi_dma16.ko`、
`yudi_scanout.ko` 和 `xnu.ko`。启动 `xnu.ko` 时应同时传入：

- `disk=/path/to/work-disk.img`
- 工作盘对应的 `root_uuid`、`boot_uuid`、`preboot_uuid`
- `console_in=/path/to/console`
- `hostdisk=/data/local/tmp/yudi-install/payload.img`
- `hostdisk_rw=0`
- 单用户启动参数 `-s`

主机侧 payload 在访客中表现为更新 payload，通常为 `/dev/md0`。不要假定设备号
固定，安装前用 `/usr/sbin/diskutil list` 和 `/dev/disk*` 核对大小与只读状态。

## 4. 在访客中写盘

在单用户 shell 中执行。`PAYLOAD_BLOCKS`、`PAYLOAD_SHA256` 以及每个组件的
`XNU_MAIN_SHA256`、`M2V_SHA256` 必须来自本次下载和清单，不能沿用其他构建。

整段事务要写进访客里的脚本文件，再用 `/bin/sh -eu` 执行。不要逐行敲进交互
控制台：交互 shell 没有 fail-fast，某一步校验失败后，后面的删除和切换仍然会
继续执行。

```sh
if ! /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/Data '; then
  /sbin/mount_apfs -o nobrowse /dev/disk3s5 /System/Volumes/Data
fi
/sbin/mount -uw /System/Volumes/Data

/bin/cat > /private/var/tmp/yudi-install.sh <<'YUDI_EOF'
#!/bin/sh
set -eu
D=/Library/GPUBundles
ACTIVE=$D/XnuCpuMetal.bundle
BACKUP=$D/.XnuCpuMetal.bundle.before-install
STAGE=/private/var/tmp/yudi-install.$$
PAYLOAD_BLOCKS=PAYLOAD_BLOCKS
PAYLOAD_SHA256=PAYLOAD_SHA256
XNU_MAIN_SHA256=XNU_MAIN_SHA256
M2V_SHA256=M2V_SHA256
/bin/mkdir "$STAGE"
/bin/dd if=/dev/md0 of="$STAGE/payload.tar.gz" bs=4096 count="$PAYLOAD_BLOCKS"
h=$(/usr/bin/shasum -a 256 "$STAGE/payload.tar.gz" | /usr/bin/awk '{print $1}')
[ "$h" = "$PAYLOAD_SHA256" ] || { echo "YUDI_INSTALL_FAIL payload $h"; exit 1; }
/bin/mkdir "$STAGE/payload"
/usr/bin/tar -xzf "$STAGE/payload.tar.gz" -C "$STAGE/payload"
P="$STAGE/payload/XnuCpuMetal.bundle"
xh=$(/usr/bin/shasum -a 256 "$P/Contents/MacOS/XnuCpuMetal" | /usr/bin/awk '{print $1}')
mh=$(/usr/bin/shasum -a 256 "$P/Contents/Frameworks/libxnu_m2v.dylib" | /usr/bin/awk '{print $1}')
[ "$xh" = "$XNU_MAIN_SHA256" ] || { echo "YUDI_INSTALL_FAIL xnu $xh"; exit 1; }
[ "$mh" = "$M2V_SHA256" ] || { echo "YUDI_INSTALL_FAIL m2v $mh"; exit 1; }
/usr/bin/codesign --verify --deep --strict "$P"
avail=$(/bin/df -k /System/Volumes/Data | /usr/bin/awk 'NR==2{print $4}')
[ "$avail" -ge 262144 ] || { echo "YUDI_INSTALL_FAIL space ${avail}KB"; exit 1; }
[ -d "$ACTIVE" ] || { echo YUDI_INSTALL_FAIL no-active; exit 1; }
if [ -e "$BACKUP" ]; then
  echo "YUDI_INSTALL_BACKUP_EXISTS $BACKUP"
else
  /bin/mv "$ACTIVE" "$BACKUP"
fi
if /usr/bin/ditto "$P" "$ACTIVE" && /usr/sbin/chown -R 0:0 "$ACTIVE" \
   && [ "$(/usr/bin/shasum -a 256 "$ACTIVE/Contents/MacOS/XnuCpuMetal" | /usr/bin/awk '{print $1}')" = "$xh" ] \
   && [ "$(/usr/bin/shasum -a 256 "$ACTIVE/Contents/Frameworks/libxnu_m2v.dylib" | /usr/bin/awk '{print $1}')" = "$mh" ] \
   && /usr/bin/codesign --verify --deep --strict "$ACTIVE"; then
  /bin/rm -rf "$STAGE"
  /bin/sync
  echo "YUDI_INSTALL_OK $xh $mh"
else
  /bin/rm -rf "$ACTIVE"
  [ -d "$BACKUP" ] || { echo YUDI_INSTALL_FAIL no-backup; exit 1; }
  /usr/bin/ditto "$BACKUP" "$ACTIVE"
  /usr/sbin/chown -R 0:0 "$ACTIVE"
  /usr/bin/codesign --verify --deep --strict "$ACTIVE" \
    || { echo YUDI_INSTALL_FAIL rollback-codesign; exit 1; }
  echo YUDI_INSTALL_ROLLED_BACK_AND_VERIFIED
  exit 1
fi
YUDI_EOF

/bin/sh -eu /private/var/tmp/yudi-install.sh
```

脚本成功时输出 `YUDI_INSTALL_OK <主程序哈希> <m2v 哈希>`。失败时先恢复备份，
并对恢复后的 bundle 重新做 `codesign --verify`；全部通过才输出
`YUDI_INSTALL_ROLLED_BACK_AND_VERIFIED`。

不要把"进入了回滚分支"当作回滚成功：回滚后的哈希和 `codesign --verify` 也必须
通过。安装成功后再核对一次 active bundle 的主程序和动态库哈希，然后停止访客。
下一次正常启动必须使用同一工作盘、KC、trust cache、Android 内核和启动参数。

## 5. 正常启动验收

至少确认：

- Android 中 `yudi_dma16`、`yudi_scanout` 和 `xnu` 已加载且没有挂起；
- 访客日志出现已安装 bundle 的路径；
- `codesign --verify --deep --strict` 通过；
- 显示桥从 `source=waiting` 进入实际内容帧，`presented` 增长；
- 启动参数仍包含本开发版所需的 AMFI/SIP 兼容设置。

只有 `presented > 0` 并抓到可见桌面，才算 bundle 安装的端到端验收通过。插件加载
成功但显示桥没有内容帧，不能视为安装成功。

## 回滚

停止访客后，进入单用户 shell，删除失败的 active bundle，把备份重命名回
`XnuCpuMetal.bundle`（同一卷内 `mv`，避免额外复制占用空间）。恢复后必须验证
组件哈希和 `codesign --verify --deep --strict`，再正常启动。不要覆盖原厂
`mac2.img` 或唯一备份工作盘。
