# 独立模式的输入恢复候选

**仅通过离线回放和 ARM64 静态链接。** 这是[键盘与触控笔配套](REC-JOINT-INPUT.md)可选的宿主输入实现。默认启动、显示桥、访客驱动和已配对的原件保持不变。

## 故障与依据

原版 [native.c](../tools/boot-native/native.c) 在 `poll` 后只调用 [yk_resume](../tools/boot-native/keyboard-hotplug.h)。休眠期间漏掉抬起事件时，普通键和修饰键已有释放保护，但笔仍可能被视为落下，手指仍被视为拖拽。机身音量上键的旧状态还能和唤醒后单按音量下键拼成退出请求。[原版回放](../tests/test_fox_input_resume.c)复现了这三项行为。普通锁屏静置不等于宿主挂起。

上轮候选在唤醒时重开键盘并结束拖拽。这会丢掉原键盘队列里已经发生的新按键。触摸原先在 `SYN_DROPPED` 后无条件抬起，[显示桥](../source/graphics/display-bridge/mac-anland-fixed-shared.c#L588)会把抬起转成释放 `BTN_LEFT`，即使手指仍按着，应用也可能提前结束拖动或响应一次点击。

本轮参考 FKI 的 `drivers/input/evdev.c`，文件 SHA-256 为 `279ef382ae19ea6b850e473d2d0735c63573b6d806e408bfbae4db73c7dd7a8d`。`evdev_handle_get_val` 在读取 `EVIOCGKEY` 时会清理同一客户端排队的 `EV_KEY`。`evdev_set_clk_type` 切换时钟可能清空非空队列。`evdev_handle_mt_request` 则能从零号槽开始读取跟踪编号，不清理 ABS 队列。这些是选择键盘事件时间和触摸槽位快照的依据。

## 当前恢复规则

[补丁](../tools/boot-menu/input-resume/native.patch)仅应用到临时构建树。[恢复逻辑](../tools/boot-menu/input-resume/input-resume.h)共用原轮询线程、DATA 通道和[休眠判定](REC-KEYBOARD.md)。前后两次 MONOTONIC 夹住一次 BOOTTIME，只有时钟差下界超过旧上界 1 毫秒以上才按挂起处理。

- **键盘**只在选中新读端时设置 BOOTTIME。唤醒时保留有效的同一读端，不查询键盘位图。先清除未提交按键，按普通键、修饰键的顺序释放已经发出的按键。用唤醒后 MONOTONIC 加睡前时钟差上界作为保守截止点，忽略不晚于该时间的事件，允许同一批里的新按键完整通过。持续按住的硬件重复值不触发按下。换节点、描述符失效或缺少可用事件时钟时，重新选择设备并舍弃旧队列。
- **触摸**在挂起恢复，或丢包后读到下一个 `SYN_REPORT` 时，先丢弃不可信的剩余报告。读到 `EAGAIN` 后恢复当前选中槽位，用 `EVIOCGMTSLOTS` 核实零号槽。只有已提交的按下且跟踪编号仍相同才保留拖动，沿用上次成功发送的坐标，不补发按下或移动。已离开、换指或读不到状态时，只在已有按下的情况下发一次普通抬起。快照不会发起新点击。
- **笔和机身键**沿用笔画取消、重新选择和等到笔尖抬起的保护。清除休眠前的两枚音量键及辅助功能连击，保留已经确认的退出请求。内置节点每轮每个最多清理 4 批，每批 32 条，未清完的留到下一轮，其他输入继续。DATA 包未完整发送时关闭损坏的流。

## 复现与证据

主仓根目录需要 Linux、Python 3、GNU patch、GCC、libdrm 开发头、ASan、UBSan。第二条另需 AArch64 GNU 静态工具链。输出目录必须为新路径。

```sh
python3 -B tests/test_fox_input_resume.py -v
python3 -B tools/boot-menu/input-resume/build.py out/rec-input-wake/candidate
```

- 当前记录在 `out/rec-input-wake/candidate.log`、`shortcut.log` 和 `pair/resume.json`。原版对照、普通候选和启用辅助功能的候选共三项通过。对照项通过代表复现了旧故障。合成时钟、临时 FIFO、管道、Unix DATA 流和模拟 ioctl 驱动真实处理函数。覆盖同读端上旧键、新键、持续重复、时钟不可用、节点替换、零号槽编号为 0、掉包后继续移动、换指、槽位查询失败、笔尖跨挂起、90 秒静置、130 条机身旧事件、主动双键退出及断链。日志里的退出请求来自合成按键，没有执行系统关机。
- 构建时核对基线 `native.c` 与 `keyboard-hotplug.h` 的完整 SHA-256。当前 ARM64 静态程序 `pair/yudi-native-display` 摘要前缀为 `3603f327`。补丁后的两个输入与回放一致，前缀分别为 `618d58cd`、`6d0ab6ee`。成品仅启用键盘和笔，这一份未开启辅助功能。
- 历史 `out/rec-input-resume/` 保留首轮回放和 `005f1575` 成品，使用当时重开键盘、结束触摸的规则。该轮证据不覆盖本轮队列和跟踪编号逻辑。

## 仍需实机验证

选用候选时需要单独配对宿主程序、现有键盘与笔显示桥和 XnuInput KC，更新配套摘要并验证后才能部署。当前原配套可直接保留。模拟没有经过真实面板固件、完整显示循环或 macOS HID。需核实挂起是否实际发生、键盘事件时基和延迟、笔尖再落、槽位编号是否跨固件重置复用、拖动在应用中的行为以及音量键退出。

短挂起且读端迟迟未获调度时，截止点可能舍弃时间归属不明确的新键。保守重开也可能丢失首键。触摸快照与读队列并非原子操作，无法证明设备重置后复用的编号仍属于同一手指。触摸协议没有专门的取消动作，无法核实编号时的普通抬起仍可能被应用判成点击。

## 带快捷键的镜像

按[组合装配](REC-COMBINED.md#装配一个可恢复的组合)准备输入。保留原重链结果，设置新的 `IMAGE` 和 `PREPARED` 路径。重打包命令额外使用 `YUDI_REC_WAKE_INPUT=1`，保持 `YUDI_REC_ACCESSIBILITY=1 YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1`，不同时启用实验音频。[可选构建](../tools/boot-menu/input-resume/guided.py)核对原快捷键版摘要，只在本轮未封装的暂存目录装入新程序。已生成的镜像及其目录不能就地替换。保留上一版作为成对恢复点。

实际带快捷键的 ARM64 程序摘要以 `574de2f9` 开头。原程序为 `b7d2d732`。离线配套差分确认，只有 `system/bin/yudi-native-display` 与两项配套记录改变。按键、笔、触摸均待真实挂起后验收。电池上报实验未并入此镜像。
