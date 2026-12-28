# macOS 报告磁盘接近满时

先保留原件，暂停大文件导入和安装。macOS 在 8 核桌面显示过 “Your disk is almost full”。仅凭这条消息无法判断是暂存、文档、APFS 共享空间还是其它项目占用，也无法建立和 CPU 配置的因果关系。启动时的宿主余量与访客可写空间需要分开看。

## 只读检查

在已经启动的 macOS 中，若已有[诊断脚本](../tools/boot-menu/storage/guest/guest-space.pl)，用普通账户在脚本所在目录执行。此工具尚未随现有首取 ZIP 发布。

```sh
/usr/bin/perl -T guest-space.pl
```

若设备上没有脚本，只需先核对 `/bin/df -kP /System/Volumes/Data` 的挂载点和可用量。末列必须是 `/System/Volumes/Data`。挂载点为 `/` 时不可把系统卷读数当作用户数据卷。无需挂载、重启或提权。

脚本返回一行 `YUDI_GUEST_SPACE1`，不记录卷设备、安装随机串、其他路径或文件名。退出码 0 表示读到了 Data 余量，1 表示未取得可信的 Data 读数。退出码不证明空间足够或其他项目可测。

| 字段 | 解释 |
| --- | --- |
| `data_available_kib` | 当前调用者在本机 Data 挂载上可用的 KiB。挂载不符、命令失败或数值异常时为 `unknown`，并跳过暂存检查。 |
| `data` | 沿用[现有助手](REC-STORAGE-HOST.md)的阈值。至多 256 MiB 为 `critical`，其上至 1 GiB 为 `warn`，更高为 `above-threshold`。Apple 的提示条件可能不同，高于项目阈值也不能保证保存成功。 |
| `host_available_kib` | 此访客工具无权取得平板工作盘所在分区的精确字节数，固定为 `unknown`。取[同一次启动预检](REC-STORAGE.md)的 `YUDI_STORAGE1 available_kib` 单独核对，注明是启动时的样本。新桥和 KC 的 `YudiWorkSpace` 只传状态等级，旧配套可能不可测。 |
| `payload_files`、`kit_files` | 分别统计与安装器格式一致的暂存归档及传输脚本文件数。 |
| `payload_allocated_kib`、`kit_allocated_kib` | 分组累计 `lstat` 返回的 512 字节块数，换算为 KiB 并向上取整，不按文件逻辑长度计算。 |
| `staging` | `measured` 表示限定清单可测。`partial` 仅计已确认的部分，未取得的项显示 `unknown`。`unknown` 表示无法核实暂存目录或卷。 |
| `reclaimable_kib` | 固定为 `unknown`。仅看元数据不能证明旧件已废弃，也无法预知 APFS 快照、克隆或共享块实际能归还多少。 |

## 暂存边界

只枚举 Data 下 `private/var/tmp` 一层，只有下列两种精确形状才会继续取元数据。检查目录、文件所有权、同卷和权限，排除链接、多重硬链接和非常规文件。不读取内容，不遍历用户目录、解压树、诊断记录、回滚插件或镜像。普通用户常常看不到权限为 0700 的安装目录内的归档，届时保留未知。

- [准备脚本](../tools/prepare-release-assets.sh)选取 12 位十六进制摘要，生成 `bundle-…` 标签。[访客安装器](../tools/guest-install.sh.in)在 `yudi-install-bundle-<12 位小写十六进制>.<8 位字母数字>` 内写入 `payload.tar.gz`。正常成功路径移除本次暂存，失败或中断可能留下它和唯一诊断资料。此工具只计归档，不估算解压后的副本。
- [传输脚本](../tools/device-launch/install-kit-guest.sh)生成 `kit-<32 位小写十六进制>.sh` 及其 `.gz`、`.b64` 两个编码副本。现有脚本没有在收到成功回执后移除这三个访客文件。文件计数不等于安装次数，名称匹配也不能证明仍有可恢复副本。

此清单不覆盖更早的手工实验目录。诊断输出只能帮助判断是否值得核对本项目残留。先保留当前工作盘、实际装入版本、校验记录和恢复件。没有排除正在使用、未完成安装或唯一副本之前，不应按通配符清理。清空客体空间也不保证宿主稀疏镜像随即归还物理块。

## 离线证据

在主仓根目录执行 `python3 -IB tests/test_rec_guest_space.py -v`。四个[合成用例](../tests/test_rec_guest_space.py)通过，覆盖真实挂载点匹配规则、0 与告警阈值、模拟 2.12 GiB、非法读数、未挂载、统计分配块、链接和权限受限。测试只使用临时夹具和模拟 `df`，不连接设备、不读取真实文档、不填盘。当前工作盘余量、旧件数量和 macOS 上的脚本执行仍待实机核对。
