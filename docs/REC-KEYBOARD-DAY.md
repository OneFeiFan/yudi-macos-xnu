# 外接键盘同一帧内的组合键

**离线候选，尚未安装。** 日常写作会用到 Control 空格切换输入法、Command S 保存、Command Tab 切应用。若外接键盘在同一个 Linux 输入报告内先报普通键，再报修饰键，原输入程序会先向 macOS 发送一次没有修饰键的按下。已在合成报告上复现。还没有证据表明原厂键盘或某一款 USB 键盘一定采用这种次序。

## 原因与改动

[原有编辑用例](../tests/test_fox_edit.py)在每次按键变化后立即提交一个独立的 `SYN_REPORT`，先按修饰键，再按普通键。这能验证映射，但没有覆盖一个报告同时带来两个变化的情况。

1. [REC 键盘](../tools/boot-native/keyboard-input.h#L196)等到 `SYN_REPORT` 后按队列顺序逐条发送。每个按下或抬起事件使用单独的 DATA 消息。
2. [输入桥](../source/graphics/display-bridge/bridge-keyboard.h#L73)为每条消息写一份键值和一份同步记录。[访客](../source/xnulinux/kexts/XnuInput/XnuInput.cpp#L351)遇到每条同步记录就提交相应的 HID 状态。因此，同一报告内的临时状态也能到达访客。
3. [候选补丁](../tools/boot-menu/keyboard-day/chord.patch)只在原队列提交前调整顺序。一个报告中只有一个普通键和至少一个修饰键，所有变化均为新按下，或均为有效抬起，且没有其他普通键保持按下时，按下先送修饰键，抬起先送普通键。修饰键之间保留原顺序。多个普通键、混合按下与抬起、已经按住其他普通键或跨报告的输入沿用原流程。

例如同一批先按 S 再按左 Command，原首报是 `修饰位 0 / 用法 22`，候选首报为 `修饰位 8 / 用法 0`，随后才是 `8 / 22`。没有增加等候窗口、按键记录、常驻服务或传输次数。原屏幕、笔、音量键、访客内核和传输协议保持不变。

## 在主仓复现

Linux 需具备 C/C++ 工具、libdrm 开发头、GNU patch、ASan、UBSan 和 AArch64 静态交叉编译器。设定已有的 QEMU 路径可包含 ARM64 边界测试。候选构建的目标目录须为主仓 `out/` 内的新路径。

```sh
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
python3 -IB tests/test_fox_keyboard_day.py -v
python3 -IB tools/boot-menu/keyboard-day/stage.py out/rec-keyboard-day/new-build
```

[生成器](../tools/boot-menu/keyboard-day/stage.py)先使用[输入恢复投影](../tools/boot-menu/input-resume/build.py)，核对原键盘头的 SHA-256，再在临时目录应用补丁。`stage(tree)` 可直接供后续临时装配调用，已经包含恢复补丁。编译选项与本轮宿主一致，键盘、笔、机身辅助功能快捷键开启，实验音频关闭。新目录只含 `yudi-native-display` 与 `keyboard-day.json`。后续如需装配，请在新的未封装目录中重新绑定输入摘要、启动套件与镜像，保留原有配对作为回退，不能替换封存件中的单个程序。

| 项目 | SHA-256 |
|---|---|
| 本轮已封存输入程序 | `574de2f953d3aef5b52fb9effaae5d08aafb6327dbf6930013431283ef39f776` |
| 候选输入程序 | `cc13d63aa85e13ad43952a9bf8f7b5ca5c80135b4ec0e2dd8201171202de6d21` |
| 临时投影的键盘头 | `7240f9fe1d1f7047badf3c32bb17961d75d07a66f1216af7851894e2b7808bdf` |

## 证据与限制

- 原版与候选使用同一份[合成输入](../tests/fox_keyboard_day.c)。合成设备和时钟经临时 FIFO 驱动实际轮询与唤醒逻辑，通过私有 DATA 套接字、桥接分支、匿名记录和 XnuInput 的键值及 HID 编码函数核对每份 8 字节报告。原版复现三个无修饰的首报。候选正确提交三个快捷键，以及双修饰撤销重做、切换应用时挂起八小时、唤醒后的首个输入法切换和丢帧后的保存。混合动作和跨报告原顺序保留，末尾无残留按键。
- [ARM64 边界测试](../tests/fox_keyboard_day_order.c)在 QEMU 上检查一至八个修饰键下普通键的 88 种位置和方向，检查多普通键及已有普通键按住时不改队列顺序。
- 上述回放不能证明 macOS 已启用简体拼音、应用完成了保存、实际切换到另一应用或物理合盖触发了休眠。实机需要在已加入简体拼音的测试账号中使用合成文档，核实普通输入、拼音候选、切应用、保存后重开和恢复输入。若外设在不同报告中先送普通键，候选不会延迟按键去猜测后续动作。
