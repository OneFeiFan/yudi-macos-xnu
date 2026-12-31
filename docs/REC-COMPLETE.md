# yudi 独立启动合装记录

2026 年 12 月 28 日在同一台 yudi 的 A 槽实测。[现行配套](CURRENT.md#26b123-开发基线)已更换内核和桌面包。本次历史实测运行包为 `b547db48`。macOS 报告 8 个逻辑 CPU 和 9 GiB 内存，WindowServer、Dock、Finder 均启动。采集结束后设备回到 Android，原因待确认。此记录只覆盖这次启动。

## 配套版本

| 部件 | SHA-256 前缀 | 范围 |
| --- | --- | --- |
| Boot 和橙狐 | `691f9d17`、`5ac36f4c` | 写入并完整回读 A 槽，B 槽和分区布局不变 |
| FKI 模块和访客内核集合 | `dcc64878`、`65cd6ba2` | 8 核启动，按可用内存分配 |
| 输入和显示桥 | `cc13d63a`、`177d2812` | 包含笔与键盘输入、唤醒后读取供电状态的改动 |
| 无线程序 | `04c7a4a3` | 普通启动路径，未启用按序切换热点 |
| 运行归档 | `2d2acf1a` | 含文件交换和首次语言配置，沿用原工作盘 |

本次用橙狐的独立启动路径，菜单对应 **macOS · 独立启动**。启动前同步存储并释放了可回收的文件页缓存。内存目标 11264 MiB，实际分配 9216 MiB，停止原因为 `low_boot`，未触发额外填充。不能据此承诺每次都有 9 GiB。采集到共享单拷贝呈现 105 帧，上传计数为 0。未验收持续运行、关机、原生双热点切换、手写笔和键盘实物。独立 USB 音频缺少匹配的访客与宿主组件，未装入。

## 重建本地安装包

源码目录为 `tools/boot-menu/complete/`。本机需已有 [内存启动配套](REC-FIT-START.md)、[唤醒配套](REC-WAKE-JOINT.md)、[供电改动](REC-WORKDAY-POWER.md)、原运行归档和本机可启动的访客内核集合。完整路径及校验值见 `build.py`、`family.py` 和 `export.py`。脚本使用本机的私有输入，公开源码本身不含固件、工作盘和设备备份。

在仓库根目录运行以下命令。只在输出目录尚未生成时装配，保留已有成品。第一步产生的 `final/` 是失败组合的中间输入，禁止部署。

```sh
set -eu
base=tools/boot-menu/complete
python3 -IB "$base/build.py"
python3 -IB "$base/family.py"
python3 -IB "$base/export.py"
cd out/rec-complete-1228/yudi-b547db4849179a97
sha256sum --strict -c SHA256SUMS
```

仅使用校验通过的 `yudi-b547db4849179a97/`。目录包含两张镜像、运行归档、配套脚本和清单。不能直接当作橙狐刷机 ZIP。镜像仅适用于已核实槽位、旧分区哈希和备份的测试机。`write-a.sh` 限定该机原始配套，已更新设备不要重刷。已装入匹配镜像的设备在橙狐解密后、访客停止时，从传入的 `prepared/` 依次执行 `sh recovery.sh check`、`sh recovery.sh stage`、`sh recovery.sh select`。再执行 `sh /system/bin/yudi-recovery.sh check` 并核对默认项为 `b547db48`。本次已选中，无需重复执行。

## 恢复注意事项

初装的 `710b9aac` 使用 `2ee97748` 访客内核集合，在无线初始化日志之后、首帧之前异常退出，[后续定位](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-INIT.md)确认日志管道访问了尚未建立的工作队列。已保留事故盘快照。随后仅改用可启动的内核集合及其配套清单和启动条件。两次共用同一套新版 Boot 与橙狐。

**本机不要直接点「恢复上一启动项」。** 上一项指向失败的 `710b9aac`。[跨项恢复方案](REC-RESTORE-SAFETY.md)已在隔离环境演练。先核对访客停机、备份和原配套，使用原 Boot 及旧橙狐，检查两条选择记录后直接恢复到原运行包 `1b570cd7`。不要让失败项成为默认启动项。此恢复路线尚未在平板演练。`early-exit.py` 仅适用于指定的首帧前故障记录。
