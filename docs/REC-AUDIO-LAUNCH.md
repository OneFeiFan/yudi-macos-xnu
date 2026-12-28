# 独立模式的本机 USB 输出选择

**离线候选，默认入口没有变化。** 交付了可由前台调用的 C 接口、ARM64 静态库，以及现有恢复启动脚本的可重放投影。设备未启动，橙狐尚无按钮可以直接使用该功能。候选只处理播放，未开放录音、摄像或音量修改。

## 启动关系

[现有菜单](../tools/boot-menu/yudi-once.hpp#L266)在运行独立会话前执行检查并移交输入和显示。恢复脚本负责管理真实的 Native 子进程、会话锁及退出。此前[选卡通道](REC-AUDIO-WORK.md)只能由 Native 的直接父进程创建，否则接收端的 PID 校验失败。

[前台启动接口](../tools/boot-menu/audio-work/launch/local.c)让原来负责执行脚本的子进程先创建匿名套接字对，将前台端经一次性的 SCM_RIGHTS 交回，在同一 PID 上执行投影脚本。现有的进程关系保持为前台 → 恢复脚本 → Native，仍由脚本登记并等待真实的 Native PID。没有增加常驻进程、命名控制端口或权限。

[脚本投影](../tools/boot-menu/audio-work/launch/owner.patch)清除调用方遗留的播放配置，预检时隐藏 FD 7，仅在启动 Native 时将这一端交给它。原 FD 8 互斥锁仍由恢复脚本管理。桥通过原启动路径取得实验开关，不继承选卡套接字。原启动流程成功后脚本发出一次 `R` 再放下自己的 FD 7。此前前台只保存用户选定的只读声卡控制句柄，不发送选卡消息。

## 接入前台

头文件为 [local.h](../tools/boot-menu/audio-work/launch/local.h)。每次会话只有一个序列化调用方。接口不判断操作来自触摸还是远端，实际前台须保留现有本机门禁。

1. 仅在用户明确同意本次播放时创建 `al_grant(true)`。未同意时不创建音频会话，沿用原本的无音频启动流程。播放许可与启动许可分开处理。
2. 用户主动打开输出列表时调用 `al_list(session,items)`。只读查询控制节点，最多列出 32 个 USB 播放端点。使用 `SNDRV_CTL_IOCTL_PCM_NEXT_DEVICE` 和 `SNDRV_CTL_IOCTL_PCM_INFO` 指定播放方向。默认不选第一项。列表给出卡号、设备号和短标签，标签须按纯文本显示，不记录到日志。查询可能阻塞，不放在绘制回调里。
3. 确认后调用 `al_choose(session,ticket)`。票号仅在本次会话和当前列表中有效，刷新、选中或失联后重新获取。可在移交显示前预选。实际交付前再次核对被固定的控制句柄和播放方向。没有选择就不打开 PCM 或发送格式。切换失败时不得猜测替代设备。
4. 仅在既有 `ready → check → ready`、本机确认和输入显示移交都通过后，才能在原 `command(false)` 的位置调用 `al_start(session,true)`。它返回需要由前台继续 `waitpid` 的脚本进程。若已经取得 PID，后续音频失败不能再次启动会话，也不能跳过原关机、等待空闲与恢复流程。
5. 用 `al_fd` 获取当前描述符，监听可读及挂断，并用 `al_timeout` 作为最晚处理时间。每次调用 `al_step` 后都重新取描述符和超时，因为第一次交接会更换描述符。启动等待限 180 秒，单次选择或撤回确认限 3.5 秒。超时仅在调用方实际推进事件循环时生效。`AL_PREPARED` 表示 PCM 已准备，不能由此宣称已经出声。`AL_UNPLUGGED` 或 `AL_REJECTED` 后须由用户重新选择。
6. `al_off` 取消待交付的选择或请求关闭已用输出。正在等待选卡回执时直接撤销整个通道。彻底撤销授权或离开控制界面时调用 `al_close`，随后释放 UI 中的列表。前台进程意外消失时，内核关闭最后一份前台端，原播放线程收到挂断后丢弃排队数据并释放 PCM。这个动作不向访客发送关机指令。

## 复现

在主仓使用 Python 3、GNU patch、带 ASan 和 UBSan 的 GCC、Linux ALSA 头和 libdrm 开发头。交叉链接另需 AArch64 GNU 工具链，目标目录须未占用。

```sh
python3 -B tests/test_fox_audio_launch.py -v
python3 -B tools/boot-menu/audio-work/launch/build.py out/rec-audio-launch/candidate
```

- `out/rec-audio-launch/pair/launch.json` 记录固定原脚本 `e7e19d2d`、投影 `yudi-recovery-audio.sh`、前台库 `libyudi-audio-launch.a` 和头文件。全脚本只做 `sh -n` 检查。交叉链接探针仅确定 ARM64 静态符号可解析，不运行目标程序。
- [回放](../tests/test_fox_audio_launch.py)使用投影中实际的 FD、PID、启动和通知片段。测试替换了系统预检、真实启动负载、显示和声卡，使用真正的 fork、shell、exec、Unix 套接字、描述符传递及 AUDIO-13 接收和撤回逻辑。没有执行完整恢复脚本。`run.log` 记录未同意、未选择、旧票号、失效控制句柄、仅列两个播放端点、额外子进程无选卡描述符、C1 → C4 → 拔出 → C1 → 关闭，以及前台未运行清理就退出时的释放。测试的假播放端只接收计数样本。
- `receipts.log` 核对本轮和 AUDIO-13 的源文件及关联系统。仍使用 AUDIO-13 宿主 `8f7dae1b` 和 AUDIO-12 桥 `17437cd3`，本轮未替换已配对原件。停止选用该投影即可保留原行为。

## 实机前的缺口

现有 OrangeFox 在移交后停止普通图形交互，并同步等待脚本退出。需要把本地授权、选卡确认和状态显示接入真实界面，在同一前台所有者里同时处理子进程退出与选卡事件。移交后的热切换还需要一个可信的本机控制界面，不能让恢复界面和桌面同时抢占输入或 KMS。当前静态库在 GNU/Linux 链接，实际集成要用恢复环境工具链重编其 C 源码，并配对宿主、桥和启动文件。Android shell 的 FD 保存行为、SELinux 策略、USB 掉线、CoreAudio 发布以及实际听感均未验证。没有改现有菜单、安装包或系统权限。
