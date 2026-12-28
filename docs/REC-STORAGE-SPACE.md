# 收件时查看平板工作盘所在分区余量

旧 KC 不提供 `YudiWorkSpace`。这个可选方案在用户主动接收一份文档时，通过原文件交换连接查询一次平板分区。它不需要重编 KC 或显示桥，不增加后台服务或端口。现有八件首取包和实机都没有安装此候选。

适用条件是平板已装好下文的配套，用户在橙狐选择了一份与工作盘同卷的普通文档，在 macOS 中打开 `Yudi-Space/Space-Exchange.command`，选择接收和一个未使用的保存位置，输入本次授权码。余量偏低或不可测时，落盘前会询问是否继续，默认取消，15 秒无操作取消。本次授权会用掉，原件保留。发送到平板仍走原 PUT。

| 返回值 | 收件开始时的宿主状态 | 处理 |
| --- | --- | --- |
| 0 | 未绑定、不同卷、样本无效或过时 | 明示无法测量，等待选择 |
| 1 | 大于 1 GiB | 正常收件，完成提示附带本次读数范围 |
| 2 | 大于 256 MiB 且不超过 1 GiB | 提醒保留原件 |
| 3 | 不超过 256 MiB | 建议取消 |

读数取决于平板文件系统对该句柄报告的可用块。它不代表 APFS Data 余量、用户配额或承诺可写的字节数。访客余量应另查[访客空间](REC-GUEST-SPACE.md)。暂停期间可用量可能变化，已有校验、同步、重名保护和发布后确认仍由[收件流程](REC-FILE-SAVE.md)负责。传输端的 FIN 或 ACK 只能证明数据送达协议层，无法证明用户最终选择保存。周期提示仍依赖[原有配套](REC-STORAGE-HOST.md)。

## 传递边界

1. [生成器](../tools/boot-menu/storage/space/stage.py)在已锁定的工作盘预检 `stat` 同次取得 `%d`，不再打开工作盘。正常预检报告不输出这个值。启动脚本只给本次 `start.sh` 子树传 `YUDI_REC_VOLUME`。已有 `ee622f63c85f22ac` 启动包的 `start.sh → start-main.sh → rec-wifi/auto.sh → guest.sh` 未清除此变量。这里做的是静态核对，离线回放拆分了预检和网络进程。
2. 新客户端仅对一次性授权的 GET 请求增加固定头 `X-Yudi-Space: 1`。原控制器完成口令、请求与半关闭检查后，用继承的本机控制通道发送 `V`。仍为 13 字节请求、6 字节应答，携带同一个租约序号。有效租约且提交 GET 的一端已半关闭时才可查询。网络进程只回同卷与否，不传路径或精确容量。控制通道失效或授权过期按原机制取消。
3. [采样函数](../tools/boot-menu/storage/space/space.h)在原降权控制器上，仅对已获授权的普通文件句柄做 `fstat`。本地设备号与预检匹配才做一次 `fstatvfs`。卡顿超过 1 秒、只读卷、无效块数或无法核对均返回 0。阈值复用已有 `host/wire.patch`。回到访客只有一个 0 到 3 的等级。客户端检测到请求耗时超过 5 秒或时钟回退时按未知处理。无独立查询接口。
4. 老客户端与新服务端保持原精确格式，不返回新头。新客户端须配新服务端，旧端可能直接拒绝请求，不能依赖自动回退。原 `Yudi-Exchange.zip` 保持可用。首次领取的固定压缩包本身位于恢复环境，不能借它推断用户工作盘分区。

## 离线重现

在主仓中使用同批的 [FILE-9](REC-FILES.md) ARM64 运行库、已验证的[八件镜像目录](REC-STORAGE-FIRST.md)、交叉 GCC、原生 C++、Perl、Python 和 QEMU。需要镜像目录里的 `kit/device/xiaomi/yudi/recovery/root/system/bin/` 两份脚本。生成器锁定源码和脚本摘要，拒绝覆盖已有输出。重建时将 `replay` 换成新的子目录名。

```sh
set -eu
umask 077
s="$PWD/out/rec-wifi-address/station"
i="$PWD/out/rec-storage-first-image/image"
export TMPDIR="$PWD/out/rec-space-next"
mkdir -p "$TMPDIR"
export YUDI_PICK_BUILD="$TMPDIR/replay"
export YUDI_RADIO_LIBS="$s/run"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
bash tools/boot-menu/storage/space/build.sh "$s" "$i" "$YUDI_PICK_BUILD"
(cd "$YUDI_PICK_BUILD" && sha256sum --strict --quiet -c SHA256SUMS)
python3 -IB tests/test_rec_storage_space.py -v
```

[用例](../tests/test_rec_storage_space.py)使用私有套接字、合成文档与真实 ARM64 控制器、受限 libslirp 回放。AppleScript 选择框由替身应答。正常样本来自合成文件所在卷，边界和失败通过测试专用 `--wrap=fstatvfs` 注入，没有填盘。记录保存在 `out/rec-space-next/`。

- 首次回放发现 `V` 响应中的租约序号偏移错误，导致验证被拒绝。修正后 `next.log` 13 项通过，含原 6 项选择与传输回归、同卷实时读取、异卷和读取失败显示未知、1 GiB 确认继续、256 MiB 取消无文件、原客户端兼容、危急放电仍拦截。
- `zip.log` 中从压缩包取出的客户端发送通过，第二项的夹具属性名与模拟网卡冲突。更名后只补测缺失卷标识的收件，`zip-get.log` 通过。测试检查 ZIP 三项内容与本次构建一致。`elf.log` 记录 ARM64 依赖，`launch-chain.log` 和 `env.log` 记录原启动脚本的传递检查。
- 到本步为止尚未重新装配或刷写。本机 `final/SHA256SUMS` 记录产物。橙狐内须配套 `yudi-recovery.sh`（f14e2e8f）、`yudi-storage.sh`（6ed6bdc3）、`yudi-files/yudi-file-picked`（d354aad2）。启动包需配 `rec-wifi/xnu-net`（ab0308d6）。现有 `guest.sh` 内容一致。下次装配要更新原文件运行件、ramdisk 及 `REC-INPUT` 等绑定，按整套核对和恢复，不能直接覆盖单个文件。独立客户端 `Yudi-Space.zip`（15f12db2）可另发，未纳入现有首取。
- 实机仍需确认橙狐同卷身份、降权后句柄权限、旧 KC 下的 macOS 登录会话提示、取消和保存。遇到无权限或不同卷必须保持未知。
