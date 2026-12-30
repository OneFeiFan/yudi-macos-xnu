# 独立模式的输入恢复候选

本页保留单项开发记录。后续进展见[独立桌面 6e4ab088](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-JOINT-HOME.md)。新版输入程序已随橙狐装机，换笔后的第一划待实测。

**仅通过离线回放和 ARM64 静态链接。** 这是[键盘与触控笔配套](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-JOINT-INPUT.md)可选的宿主输入实现。默认启动、显示桥、访客驱动和已配对的原件保持不变。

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

旧组合菜单已退役。[唤醒输入构建](../tools/boot-menu/input-resume/guided.py)只更新独立输入程序，需匹配原快捷键版摘要和新暂存目录。原菜单镜像使用[恢复镜像配方](../tools/reproduce/fox/README.md)，保留已核对的成对恢复点。

实际带快捷键的 ARM64 程序摘要以 `574de2f9` 开头。原程序为 `b7d2d732`。离线配套差分确认，只有 `system/bin/yudi-native-display` 与两项配套记录改变。按键、笔、触摸均待真实挂起后验收。电池上报实验未并入此镜像。

## 桌面工作中更换笔设备节点

[独立桌面](https://github.com/OneFeiFan/yudi-macos-xnu/blob/cffb2de923197b4550fc91c7fd302dddee3b17fc/docs/REC-JOINT-DAY.md)的 `e7f4e3b6` 配套使用 `7e3a5d7c`。它已有[唤醒首笔保护](REC-INPUT-DAY.md)。这一轮覆盖桌面保持唤醒时的另一种情况。旧节点改名后仍有目录项、未报挂断，原名已经指向另一个输入设备。旧读端只检查链接数，仍可发送旧压力变化。若更换时原笔正落下，显示桥还会定期刷新旧状态。两种笔的离线对照都观察到访客 HID 连续四次刷新仍保持按下。

[可重放补丁](../tools/boot-menu/input-resume/pen-rebind.patch)把已有的同名节点身份检查复用到输入目录变动通知。即使内核未接受 BOOTTIME 时钟，也会记住打开时的节点名。目录变动后先比对旧读端和当前路径的设备号、inode，再决定是否读取积压事件。节点更换后使用原有取消、重新选择和抬笔确认机制，新笔仍落下时须先抬起。没有额外轮询、后台进程或协议。键盘、触摸、桥、访客 HID、显示时序和绘制代码保持原样。

### 离线复现

在主仓根目录运行。需 [首笔构建工具](REC-INPUT-DAY.md)、C++ 编译器和 Anland 本地仓。测试仅读取上游 `c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d` 的 `anland_tablet.h` 并比对其摘要。缺少 Anland 时用例会跳过，没有 QEMU 时仅跳过 ARM64 回放。生成独立候选不需要模拟器。若无本机验收镜像，可省略 `--reference`，回执将明确标为未核对原件。

```sh
export ANLAND_REPO="$PWD/out/native-recipe-test/anland.git"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
python3 -B tests/test_rec_input_resume_rebind.py -v
python3 -B tools/boot-menu/input-resume/rebind.py out/rec-key-resume-1228/new \
  --reference out/rec-joint-day-1228/session/image/kit/device/xiaomi/yudi/recovery/root/system/bin/yudi-native-display
```

- [回放](../tests/test_rec_input_resume_rebind.py)使用可替换的 FIFO、模拟 evdev 能力与时钟、真实目录通知和 Unix DATA，经 [bridge-pen.h](../source/graphics/display-bridge/bridge-pen.h) 到 [YudiPenHID](../source/xnulinux/kexts/XnuInput/YudiPenHID.h)。M80p 和 P81c 分别组合有无事件时钟、换入时落笔或抬笔，共八种。ASan/UBSan 与静态 ARM64 QEMU 均通过。无关通知保持笔触，换代舍弃两条旧事件、只取消一次、首个新点划有按下和抬起，交叠的 Meta 保持按下直到真实释放。
- 本地证据在 `out/rec-key-resume-1228/{before,after,arm,build}.log` 与 `candidate/rebind.json`。静态 ARM64 程序 SHA-256 为 `481b4b63c1c4420b20109ff7b2bdaec1506e8a801c5d0c675d7f4b54f9255f32`。原有构建输入未变，新加投影器和补丁。未封包或部署，保留原配套。
- 该故障是可复现的事件序列，尚无实机记录证明 yudi 固件会这样换节点。目录通知不可用、身份检查与实际读取之间再次换代、固件同节点内静默重置均未覆盖。正式接入需重新绑定启动器和输入摘要、装配独立镜像，并确认真实换笔和触控互不干扰。恢复时使用原配套，勿在旧镜像内单换程序。
