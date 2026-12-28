# 切换热点时，文档送到平板了吗

本页保留单项开发记录。后续进展见[独立桌面 6e4ab088](REC-JOINT-HOME.md)。新版分发包已随橙狐装机，已下载的旧助手需另行更新。实机收发待验证。

发送后如果没有收到完整确认，请保留原件，先检查平板的收件目录。若已有同名副本，请核对内容。确认缺失后再授权发送。助手不会自动重发。

## 适用范围

这是一项离线候选。实装配套仍为源码树 `2b395354`、启动器 `e7f4e3b6`、恢复镜像 `2150dc81`。镜像清单与安装包中的 Finder ZIP `789ef796`、首取控制器 `2512ec1f` 和日常收件控制器 `5d54dd93` 一致。首取控制器只负责分发助手。传送个人文档时由日常控制器处理。

[已有上下线测试](../tests/test_fox_combined_flow.py)包括外网通断时本地传输继续和拒绝旁路客户端。这里模拟已经建立的本地连接中途断开。未观察到真机从热点 A 切到 B 一定会断开本地通道。

## 可复现的缺口

[收件端](../tools/boot-menu/files/exchange.c)的 `receive_file` 核对内容和 EOF 后，先以不覆盖方式发布副本并同步目录，再返回 HTTP 201。下面两种情况在旧版助手中都返回 1，无法根据本机结果判断收件目录中是否有文件。

- 真实 ARM64 控制器已正常返回 201，模拟链路将回执全部丢弃。收件端返回 0，唯一的完整副本可重新打开。
- 同样的 74,514 字节文件在中途丢失末字节。发送端已把全文交给连接，收件端只收到前缀，返回 1，目录为空。

[候选](../tools/boot-menu/files/continuity/stage.py)沿用原授权、校验和一次连接。在发送最后一块前标记等待确认。空文件在发送请求头前标记。只有匹配的 201、零长度、正确摘要和正常 EOF 都收齐才清除标记。标记未清除时菜单返回 9，告知副本可能已保存。传输没有重试、探测目标目录或自动改名。接收路径和旧非菜单调用保持原行为。

| 故障点 | 菜单返回 | 收件端 |
| --- | ---: | --- |
| 最后一块之前收到终止信号 | 1 | 未发布 |
| 发送中源文件替换 | 7 | 未发布 |
| 传输完整但回执丢失、空文件回执截断、回执带额外字节 | 9 | 已发布 |
| 链路丢失正文末字节 | 9 | 未发布 |
| 回执完整，随后发现源文件有新版 | 8 | 保留先前版本 |
| 正常回执且原件一致 | 0 | 已发布 |

## 离线复现

从仓库根目录运行。配套需有 `session/{installer,image/ramdisk.sha256,prepared/candidate.conf}`，另需可执行的 QEMU AArch64、Python 3 与 Perl。测试只使用临时合成文件和私有 Unix socket，替代选择对话框、收件权限应答与本地链路。实际运行从配套取得的 ARM64 收件控制器和库。测试将回执丢弃之前，先检查控制器确实发出完整 201。

```sh
set -eu
d="$PWD/out/rec-transfer-continuity-1228"
mkdir -p "$d"
export TMPDIR="$d"
s="$PWD/out/rec-joint-day-1228/session"
q="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
t=tests/test_rec_transfer_continuity.py
python3 -IB "$t" "$s" "$q" --before
python3 -IB "$t" "$s" "$q"
python3 -IB "$t" "$s" "$q" --edges
python3 -IB tools/boot-menu/files/continuity/stage.py \
    "$s/installer/rec-files/Yudi-Exchange.zip" "$d/candidate.zip"
```

证据为 `out/rec-transfer-continuity-1228/{baseline,after,edges}.log`。输出必须使用新文件名，拒绝重复投影和其它基线。候选 97,702 字节，六个成员的顺序和权限沿用原包，仅 `choose.pl` 有差异。对照摘要如下。

| 条目 | SHA-256 |
| --- | --- |
| 候选 ZIP | `5bae5974115ff0695cf0a16cf5fa63c2147cb55036e363017bd96641ab4185a5` |
| 候选 choose.pl | `ac1390d432f84815d126d01f40dfafe611bab2d20f53754488814823de167d77` |
| 使用同一脚本的四件基础 ZIP | `f6a30fa2df933b7c7fbf75e162e1c2a0b3381e554fc947c0575ae04ef11f1fe9` |

## 接入和撤回

仅试用助手时，单独解压到新目录，从该目录运行 `Exchange.command`。旧助手保持可用。撤回时打开原目录的入口即可。没有修改设备或安装包。

## 首取联合候选

[联合构建器](../tools/boot-menu/joint-day/files.py)已支持显式启用。先按联合构建的原有方法调用 `rebuild/bundle.py` 的 `unpack` 并由 `KIT['materialize']` 从 `inputs/components` 生成一份全新、可丢弃的初始安装器。对未修改的安装器只调用一次以下入口。不要把原有实装目录作为输出，也不要先构建默认助手再运行这一步。

```python
from pathlib import Path
import runpy
files = runpy.run_path('tools/boot-menu/joint-day/files.py')
changes = files['apply'](kit, inputs/'projection', inputs/'client', continuity=True)
```

`kit` 和 `inputs` 是当前构建私有目录中的 `Path`，均在主仓 `out/` 下。交叉编译沿用原 ARM64 工具链、站点运行库与固定的 `libssl-dev_3.0.13-0ubuntu3.18_arm64.deb`，用 `YUDI_FILES_SSL_DEV` 传入该包。返回值只含 `system/bin/yudi-files/Yudi-Exchange.zip` 与 `system/bin/yudi-files/yudi-file-first` 两个 CPIO 条目的字节。安装器的客户端、桌面锁、互传及首取配套同时更新，投影只换 ZIP。完整镜像还要沿用同一批的双热点投影、启动器核验、镜像与安装器封装。单独套用这两件不能生成可安装的恢复镜像。

| 联合候选 | SHA-256 |
| --- | --- |
| ARM64 首取控制器 | `a7b5ba92a90f65825c6155bf50d9c5a5bb1ae913c5c42fde500a905d0039ae22` |
| 互传收据 | `4de5a5299ac7ee800e08531ea61e77596d2cc07aed402b7a8da125a7203c04ce` |
| 首取收据 | `d5adb259985b9a62f197149f2d9082fbb3ae4e3adb09423591cda234feab4160` |

### 验收实收文件

以下命令使用上述独立临时装配。`d` 指向含新 `installer/` 和 `inputs/` 的目录，`YUDI_FILES_BASE` 指向上一批实装的只读配套。仅使用合成文档和临时私有管道。模拟橙狐选中和一次确认，选择头文件与双热点投影逐字节核对，实际运行 ARM64 首取控制器、libslirp 和 curl。

```sh
d="$PWD/out/rec-delivery-1228"
export TMPDIR="$d" YUDI_PICK_BUILD="$d" YUDI_FILES_CONTINUITY=1
export YUDI_JOINT_FILES="$d" YUDI_FILES_BASE="$PWD/out/rec-joint-day-1228/session"
export YUDI_FILES_PROJECTION="$d/inputs/projection" YUDI_FETCH_CLIENT="$d/inputs/client"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
export YUDI_FIRST_FLOW="$PWD/out/rec-startday-1228/pick/flow"
python3 -IB tests/test_rec_joint_files.py -v
```

本次 `out/rec-delivery-1228/controls.log` 记录新构建的收据。`first.log` 记录 curl 实收 `5bae5974`，其中 `choose.pl` 摘要为 `ac1390d4`。运行这份实收脚本，正常发送返回 0，源文件变化返回 7 或 8，回执丢失、链路丢失正文末字节都返回 9，收件端分别保留完整副本或不留副本。新旧控制器与 ZIP 的两种交叉组合均拒绝。`compat.log` 记录省略 `continuity` 后重建的六个配套文件与 `e7f4e3b6` 实装件逐字节一致，且拒绝二次投影和非布尔开关。临时目录只保留文件通道验收所需部分，不能作为完整安装器使用。

尚需在正式配对的镜像上验收实物热点切换、Finder 通知可见性和真实重连。本节不据此推断实装已更新。
