# 唤醒后保留第一笔

回放复现了同一支笔在宿主挂起后丢掉首个点划的问题。可选修复已通过两种笔的离线用例并编译为 ARM64 程序。未修改旧版、封装镜像或接入平板。

## 对照版本

[会话恢复候选](REC-SESSION-SAFE.md)的启动器 `b87b688d` 对应橙狐 `68ed03c7` 与运行归档 `22b54165`。橙狐内置 `cc13d63a`，启用键盘、笔和机身辅助功能。归档 `REC-INPUT.json` 记录桌面 KC `e062e4ff`、含手写笔的输入对象 `6896877e` 和显示桥 `177d2812`。它已包含[同报告组合键修正](REC-KEYBOARD-DAY.md)与[供电恢复](REC-WORKDAY-POWER.md)。本次沿用这组证据，不改供电、无线、桌面渲染或访客驱动。

## 丢失的位置

1. 用户挂起前已将笔移开。唤醒后在宿主输入循环首次被调度前，用笔写下一个点并抬笔。笔驱动已经排好落笔、坐标、压力与抬笔的报告，当前状态却是抬笔。
2. [原恢复逻辑](../tools/boot-menu/input-resume/input-resume.h)在派发可读事件前，保留符合条件的键盘队列，但对两支笔都执行 `yp_remove`。关闭旧读端后，新读端的快照无法还原已经结束的动作。
3. 本机内核树 `drivers/input/evdev.c` 的 `evdev_release` 和 `evdev_open` 分别释放和新建客户端队列，`evdev_set_clk_type` 在读端已有事件时还可能清空队列。参考文件 SHA-256 为 `279ef382ae19ea6b850e473d2d0735c63573b6d806e408bfbae4db73c7dd7a8d`。

[补丁](../tools/boot-menu/input-day/idle-pen.patch)只在新打开的笔设备上设置一次 `CLOCK_BOOTTIME`。沿用键盘已有的挂起判定。只对睡前空闲、没有未提交报告或待抬笔状态、原设备节点与打开的文件仍匹配、轮询仅显示可读且有可靠时基的笔，保留其现有队列。唤醒后单调时钟加睡前时钟差上界作为保守截止点。遇到不晚于截止点的事件就丢弃该批剩余部分并恢复快照，避免拼接两次笔划。已有的笔划取消、等待抬笔、丢帧重同步和重复笔源抑制仍有效。没有额外采样线程或后台服务。

## 离线重建

在主仓根目录运行。需要 Python、GNU patch、libdrm 开发头、宿主 GCC 与 ASan/UBSan、AArch64 Linux 静态交叉工具链。设置本地 QEMU 路径后可运行 ARM64 夹具。

```sh
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
python3 -IB tests/test_rec_input_day.py -v
python3 -IB tools/boot-menu/input-day/stage.py out/rec-input-day-1228/next \
  --session out/rec-session-safe-1228/candidate
```

[生成器](../tools/boot-menu/input-day/stage.py)复用键盘版的 `stage(tree)`，在临时目录核对并更新 `pen-evdev.h` 和 `input-resume.h`。目标目录必须是新路径。只有源码时可省略 `--session`，此时没有本地镜像、归档与桥的参考校验。完整参考校验也不代表已生成可安装包。

| 条件 | 对照 | 修复后 |
|---|---|---|
| M80p 和 P81c，模拟输入时钟跨 8 小时，挂起前没有在写，唤醒后首点与 Ctrl+Space 同批到达 | 每种笔均丢掉该点的 9 个事件，快捷键保留 | 两种笔均有完整落笔和抬笔，坐标、归一化压力和快捷键顺序正确 |
| 第一次写下后持续接触，随后带着该笔划再次挂起 | 本轮不重复已有保护用例 | 首次接触保留，再次挂起取消旧笔划，继续按住无新笔，抬起后可写 |
| 跨界旧时间、SYN_DROPPED、未完报告、节点改名并替换、无 BOOTTIME 读端 | 沿用保守重开规则 | 不把旧事件接成新笔划，后续完整书写可用 |

[回放入口](../tests/test_rec_input_day.py)在临时目录复用已有 FIFO 和 ioctl 夹具。[联合用例](../tests/test_rec_input_day.c)额外模拟关闭 evdev 客户端时丢弃该读端剩余队列，核对实际轮询、键盘与笔的 DATA 输出。宿主 ASan/UBSan 和 ARM64 QEMU 均通过。ARM64 的替换节点用例还把旧读端的事件时间设为唤醒之后，确认仅凭时间无法绕过节点检查。此处验证到 DATA 数据流，未验证实际笔在 NVT 固件下的中断顺序、合盖是否真会挂起、macOS 收笔或应用落墨。若睡前笔未离开、时间无法判定或睡前旧事件与新首点混在一批，仍可能漏掉首笔。普通锁屏空闲不算挂起。

## 产物和恢复

证据目录 `out/rec-input-day-1228/` 含 `before.log`、`after.log`、`arm.log`、`build.log`、`build/input-day.json` 和 `local.sha256`。临时源投影和夹具可执行文件已清理。独立静态 ARM64 程序 `build/yudi-native-display` 为 575624 字节，SHA-256 为 `7e3a5d7ce8ac8176cdcc22a3b00ec065488b4ddd25dde1a45e3caabf92afbd7b`。

现阶段没有安装变更需要撤销。后续部署须先为新程序生成一套新的橙狐镜像和对应配对收据，核对其他成员未变。旧参考件 `out/rec-session-safe-1228/candidate/{image,prepared}` 保留原样。回退时用已实际部署且核对过的整套镜像与运行包，不可只换单个程序、把离线候选认作当前实机版本或切回已知失败的 `710b9aac`。
