# 通过 XnuDisk 安装访客图形 bundle

这份说明补齐从公开 GitHub Actions 产物到工作盘内
`/Library/GPUBundles/XnuCpuMetal.bundle` 的可重复安装流程。它修改 APFS
Data 卷，只应在停止访客后的可丢弃工作盘或已经备份的工作盘上执行。

## 1. 准备产物和回滚副本

从 `Build yudi Metal guest bundle (arm64e)` 下载
`yudi-guest-metal-arm64e`，并使用其中的：

- `XnuCpuMetal-arm64e.bundle.tar.gz`
- `SHA256SUMS`

先保留当前访客 bundle。若工作盘中已有同名备份，记录其路径与 SHA-256。不要把
50 GB 工作盘、KC、trust cache 或 Apple SDK 上传到公开仓库。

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

在单用户 shell 中执行。`PAYLOAD_BLOCKS`、`PAYLOAD_SHA256` 和
`BUNDLE_MAIN_SHA256` 必须来自本次下载和 `SHA256SUMS`，不能沿用其他构建。

```sh
if ! /sbin/mount | /usr/bin/grep -q ' on /System/Volumes/Data '; then
  /sbin/mount_apfs -o nobrowse /dev/disk3s5 /System/Volumes/Data
fi
/sbin/mount -uw /System/Volumes/Data

d=$(/usr/bin/mktemp -d /private/var/tmp/yudi-install.XXXXXX)
/bin/dd if=/dev/md0 of="$d/payload.tar.gz" bs=4096 count=PAYLOAD_BLOCKS
h=$(/usr/bin/shasum -a 256 "$d/payload.tar.gz" | /usr/bin/awk '{print $NF}')
/bin/echo "PAYLOAD_SHA256=$h"
test "$h" = PAYLOAD_SHA256

/bin/mkdir "$d/payload"
/usr/bin/tar -xzf "$d/payload.tar.gz" -C "$d/payload"
test "$(/usr/bin/shasum -a 256 \
  "$d/payload/XnuCpuMetal.bundle/Contents/MacOS/XnuCpuMetal" |
  /usr/bin/awk '{print $NF}')" = BUNDLE_MAIN_SHA256
/usr/bin/codesign --verify --deep --strict "$d/payload/XnuCpuMetal.bundle"
```

确认目标 backup 已存在且可读后，替换 active bundle：

```sh
active=/Library/GPUBundles/XnuCpuMetal.bundle
backup=/Library/GPUBundles/BACKUP_BUNDLE_NAME
test -d "$backup"
/bin/rm -rf "$active"
if ! /usr/bin/ditto "$d/payload/XnuCpuMetal.bundle" "$active"; then
  /bin/rm -rf "$active"
  /usr/bin/ditto "$backup" "$active"
  exit 1
fi
/usr/sbin/chown -R 0:0 "$active"
if ! /usr/bin/codesign --verify --deep --strict "$active"; then
  /bin/rm -rf "$active"
  /usr/bin/ditto "$backup" "$active"
  exit 1
fi
/bin/rm -rf "$d"
/bin/sync
```

再次核对 active bundle 的主程序和动态库哈希，然后停止访客。下一次正常启动必须
使用同一工作盘、KC、trust cache、Android 内核和启动参数。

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

停止访客后，进入单用户 shell，删除失败的 active bundle，再用第 4 步相同的
`ditto` 方法恢复 backup。恢复后验证签名和哈希，再正常启动。不要覆盖原厂
`mac2.img` 或唯一备份工作盘。
