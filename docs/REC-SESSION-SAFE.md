# 独立启动、断连和恢复

2026 年 12 月 28 日 · yudi · 26B123 · B13

本页记录 [b547db48](REC-COMPLETE.md) 之后的离线候选。当前实机配套及回退包见[开发基线](CURRENT.md#26b123-开发基线)。

## 改了什么

| 以前的情况 | 本轮处理 | 验证边界 |
| --- | --- | --- |
| 访客 `2ee97748` 在首帧前访问空工作队列 | [Wi-Fi 控制器先建队列](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-INIT.md)，父类复用原对象 | 交叉链接和异常路径回放通过，尚需真实扫描、关联和切换 |
| 上屏后的记录可能在复位时丢失 | [记录脚本](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/session/receipt.py)先同步临时文件，再原子替换，最后同步父目录 | 文件与目录失败分别演练。不能据此推断先前的重启原因 |
| 上一启动项指向失败版本 | [恢复保护](REC-RESTORE-SAFETY.md)核对完整启动器摘要，预览、选择和运行均拒绝该版本 | 原配套的分区核验和跨项恢复只在隔离环境演练 |

启动沿用原 `YUDI_REC1` 文件和权限。仅在阶段变化时写入。出现 `step=gesture` 表示显示程序报告了停机请求，`step=stop` 表示检测到停止文件。两者都要继续等停机回执。首个错误会保留到这次会话结束。`presented` 表示收到共享帧及后续显示提交回执，只有 `returned` 同时覆盖正常停机和清理。若记录不可写或版本不符，保留凭据缺失的结论，不能把旧会话错误归给当前访客。

## 离线构建

干净源码可跑以下定向用例。依赖 Linux、Python 3、常用 shell 工具和项目测试编译器。

```sh
python3 -IB tests/test_rec_session_receipt.py -v
python3 -IB tests/test_rec_restore_safety.py -v
python3 -IB tests/test_rec_wifi_init.py -v
```

完整装配依赖本机的橙狐构建树和编译对象、旧镜像、[已配套桌面](REC-COMPLETE.md)及[新版访客产物](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-INIT.md)。旧 `final/installer` 只提供经过摘要验证的内存、无线和供电组件，不能启动其旧运行包。当前可启动的 `family/` 用作逐项对照。原有工作盘和密钥不打入公开源码。构建目录已有成品时直接引用，不能叠写。

```sh
set -eu
src=tools/boot-menu/session
out=out/rec-session-safe-1228
python3 -IB "$src/relink.py" "$out/guarded/link"
python3 -IB "$src/kit.py"
python3 -IB tests/test_rec_session_kit.py
```

[菜单链接](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/session/relink.py)沿用已有编译对象，只改恢复目标检查和停机阶段解析。[装配器](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/session/kit.py)重建 REC 并按更新后的长度重写 CPIO 项，核验未改成员和原始元数据，再核对最终镜像、工具与运行归档。输出目录 `candidate/` 含 `image/recovery.img`、`prepared/` 和 `build.json`。Boot 继续沿用 `691f9d17`。不得把整目录当作刷机 ZIP。

## 本机候选和恢复演练

| 部件 | SHA-256 前缀 |
| --- | --- |
| 橙狐镜像 | `68ed03c7` |
| 无线驱动所在访客内核集合 | `e062e4ff` |
| 启动器 | `b87b688d` |
| 运行归档 | `22b54165` |

CPIO 共 4422 项，只有菜单程序、启动脚本和选择器发生改变。80 个运行文件中 6 个发生变化，包括内核集合、启动与校验文件。额外核对了 `boot-probe.sh`，唯一变化是访客内核集合的校验值。输入、无线站点、供电桥、八核配置、内存策略和 GPU 路径均沿用实机合装版。

[隔离演练](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tests/test_rec_session_kit.py)使用打包后的两张橙狐镜像和真实归档，分别在只读挂载的系统目录和临时数据目录中运行。只有存储身份、硬件节点、启动参数等来自模拟环境。旧橙狐拒绝选择新运行包，新橙狐通过普通启动预检与双热点入口检查。保留新镜像直接退回旧项会被拒绝。在旧橙狐环境恢复 `b547db48` 后原预检通过。未启动访客，未连接平板或打开工作盘。

**恢复时先核对目标配套。** 若将来从 `b547db48` 直接升级到本候选，须确认访客停机和恢复目标未改变，恢复旧 `5ac36f4c` 橙狐并在其中选择原运行包。更早的 `1b570cd7` 必须按[跨项恢复](REC-RESTORE-SAFETY.md)单独核对，不要经过已知失败版本。

## 下一次硬件窗口

保持原盘、备份和现用镜像配套可恢复。首次实机验收须先核对实际运行核、橙狐和默认项，随后只补这版缺少的证据。

1. 对同一次冷启动，核对无线日志通过队列初始化、进入桌面、共享帧呈现及实际内存与核数。
2. 使用当前授权的两个临时测试热点，确认菜单能扫描、连接、获取租约、打开网页并切换。之前的授权与网络名称不能作为本次连接凭据。
3. 在可安全停机时检查请求、访客停机、模块归还和橙狐返回。若再次断连，先比对启动标识、当前启动项和会话号，保留下次开机的 PMIC、pstore 和重启原因。不得把 `1650` 的失败当作 `6457` 的退出原因。
