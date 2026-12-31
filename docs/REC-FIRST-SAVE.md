# 从橙狐领取助手，再用收到的助手保存文档

本轮验证 [首次领取](REC-ONBOARD.md) 与访达收件是同一批配套。在本次装配中，内置的 `Yudi-Exchange.zip` 已包含[保存检查](REC-FILE-SAVE.md)。旧安装包与已解压的旧助手不会自动更新。

以下四文件记录来自普通版。[附带 Wi-Fi 确认器](REC-DESKTOP-FETCH.md)的版本另含应用入口和属性文件，复用同一份接收代码。

## 使用步骤

1. 在橙狐选择“macOS · 首次领取访达助手”，按[首次领取说明](REC-ONBOARD.md)取得 ZIP，解压到一个新的位置。请保留旧版本，避免误用同名旧文件。
2. 下次启动前，单独授权“发送一份文档”。领取 ZIP 的授权不能继续取个人文档。
3. 进入 macOS，打开本次领取的 `Yudi-Exchange/Exchange.command`，选择接收副本。选择重启后仍可用的本地目录和新文件名，保留原扩展名。等待确认期间请勿移动该目录。
4. 如提示未确认，先核对保存位置与移动后的目录。传输已结束时，接收端也可能无法确认最终名称和内容。请勿直接覆盖或删除原件。

## 这一轮实际验证了什么

[联合回放](../tests/test_fox_first_save.py)使用合成文档和三个独立的一次性授权。脚本在私有临时目录展开安装器里的 ARM64 运行库，逐个核对 `RUN.sha256`，给临时加载器设置执行权限。橙狐菜单处理代码在离线测试中运行，图形交互和桌面启动由替身代替。ARM64 授权控制器和 libslirp 由 QEMU 运行，curl 与 Perl 通过私有 Unix 管道接入合成以太网，不产生外部流量。

- 首次领取经 `yudi-file-first` 和 curl 下载公开 ZIP。核对实收内容与安装包及本轮构建一致，只从下载结果解出四个普通文件。结束首取会话，清除传输目录。
- 两次收件分别启动新的文档授权。Perl 直接加载解包目录的 `choose.pl`，经 `%INC` 确认实际路径，回读对应文件摘要并与收到的 ZIP 成员逐项比对。普通文档由 `yudi-file-picked` 提供。
- 第一次完整收到 74,263 字节。客户端退出后，用一个新进程重新打开所选路径，内容摘要与源文件一致。传输和访客均返回 0。
- 第二次在目录同步后移动父目录，并在原路径放入另一份文档。传输返回 0，访客返回 3，表示最终保存未确认。移动后的完整副本仍能重新打开，原路径下另建的文档也完整保留。

| 本次验收件 | SHA-256 |
|---|---|
| 安装包与首取 ZIP | `4821cb6e85d19639a91ae6561f11321acad241214b5d534335df34f9c984fd3c` |
| 实际加载的 `choose.pl` | `e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64` |
| `yudi-file-first` | `db75fa746c9237d8e34a0782a105572ffad705cd6b106be108d15b37749e3eb0` |
| `yudi-file-picked` | `5d54dd937d7184855bffaf19c2602ee43ded7bb967a10be5880a003a3e1b50bc` |

## 离线复现

从主仓根目录执行。`YUDI_ONBOARD_BASE` 应包含尚未应用首次领取补丁的联合菜单 `link/menu`。`YUDI_STARTDAY` 应包含本批 `first/user`、`installer/rec-files`、`installer/rec-onboard`、`installer/rec-radio/station` 和 `pick/flow`。构建目录保持只读。指定本机 `qemu-aarch64-static` 路径和一个较短的测试目录，以免 Unix 套接字名过长。

```sh
export YUDI_ONBOARD_BASE="$PWD/out/rec-workday-1228"
export YUDI_STARTDAY="$PWD/out/rec-startday-1228"
export YUDI_FIRST_FLOW="$YUDI_STARTDAY/pick/flow"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
export YUDI_PICK_BUILD="$PWD/out/rec-first-save"
mkdir -p "$YUDI_PICK_BUILD"
TMPDIR="$YUDI_PICK_BUILD" python3 -IB tests/test_fox_first_save.py -v
```

[安装工作流](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/workflows/install-kit.yml)手动选择 `b13` 和 `fki-loans-v1` 时，还会运行不需要完整橙狐目录的回放。它从同一份 `pick.hpp` 生成选择器，直接模拟确认，使用已组装的控制器、ZIP 和运行库。该模式已在本地运行，未验证远端执行。它覆盖下载和保存，不覆盖菜单布局、触摸或滑动确认。缺少输入时直接运行测试脚本会报错。

安装器内的加载器可以只具备数据文件权限。直接从安装器目录执行它会阻止 QEMU 启动网络回放并表现为 DHCP 超时。临时展开后只给加载器设置 0755，原安装包保持不变。

**验证边界**　未在设备执行。弹窗、路由查询、拨号和目录移动使用测试替身。实机仍需确认橙狐显示与触摸、系统 curl 与访达解压、APFS 同步和重启后文档重开。新进程重开不能证明掉电后的持久性。
