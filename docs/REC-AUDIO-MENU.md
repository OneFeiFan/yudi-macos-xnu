# 启动前选择本次 USB 输出

**可选实验，已做离线界面回放与 Android ARM64 部分链接。** 现有菜单、已配对恢复镜像和启动包没有被改写。以下是启用实验版后的预期操作。尚未在平板上看到此页面或听到真实输出。

## 本机操作

1. 插好 USB 耳机或声卡，解锁恢复环境中的用户 0。在「重启」菜单打开 **macOS · 选择本次 USB 音频输出**。打开页面不会查设备。
2. 点 **查找或刷新 USB 输出**。只列有播放方向的 USB 声卡。用「上一个输出」「下一个输出」核对设备名称和编号。选择界面不写入录音授权，也不改变音量。
3. 60 秒内滑动确认当前设备并启动 macOS。返回、失焦、超时、熄屏、录屏或远控会取消未提交的选择。没有选择时仍可返回使用原来的普通启动入口。
4. 启动后只有本次选中的输出可以播放。拔出、失效或拒绝后关闭本次音频，不会改用另一张卡。此页不会接管桌面输入。在本版本中，拔出后要到下次启动时重新选择。

USB、单次 Wi-Fi 授权和文件交接使用独立入口。本次未提供合并选择。播放端和启动包必须配套，设备符合列表条件也可能在打开 PCM 时因忙碌或格式不支持而失败。

## 工作方式

- 橙狐的 `reboot` 是覆盖层。投影先关闭覆盖层并进入 `yudi_audio_review`，由用户在专页点按才发起查找。单次查询在临时线程中执行，取消后即使迟到也不会显示旧结果。名称和编号直接绘制，不写入 DataManager 或命令行。只有两项都经过同一轮渲染与翻屏，才允许滑动。换项会清除已显示标志。
- 复用[前台启动和选卡接口](REC-AUDIO-LAUNCH.md)及原 `YudiRecoveryHost`。预检仍调用既有检查。通过后，按原顺序释放触摸和显示并暂停 MTP，再交接已选的只读控制句柄。已撤回的请求不会变成普通启动。控制句柄失效时不再选择别的声卡。
- 交接后只处理原脚本的进程状态和音频确认通道，既有主线程负责等待，没有额外守护进程、桌面按键监听或触摸注入。播放端拔出、拒绝、超时或挂断后，前台关闭授权并继续等待脚本正常收尾。启动脚本的返回码和显示恢复顺序保持原样。脚本成功不代表音频已出声。
- [投影工具](../tools/boot-menu/audio-work/menu/stage.py)在新目录生成 XML、事件处理、渲染、失焦保护及 `libfoxui` 的 Android.bp 配套。复用 AUDIO-14 的 C 源码和同一份启动器投影，由 Android 工具链重新编译 C 文件。不会嵌入 Linux 静态库。

## 离线复现

需要已有的 FILE-11 联合菜单，包含首次领取、文件与 Wi-Fi 页面。交叉编译另外需要当前 OrangeFox 16 只读源码、Clang r547379 和已有的 Soong 编译参数。参考构建使用 `build.twrp_yudi.6.ninja` 中 `libfoxui_android_arm64_armv8-2a-dotprod_static.cFlags1`。不同的分片或配置需先核对。输出目录须为新路径。

```sh
set -eu
M=tools/boot-menu/audio-work/menu
IN=out/rec-shift-1228/link/menu
ORIG=out/fox-image-1227/candidate
W=out/rec-audio-menu-example
FOX=$(cat "$ORIG/source")
python3 -IB "$M/stage.py" "$IN" "$W/menu" --android "$FOX"
YUDI_AUDIO_MENU="$IN" YUDI_FLOW_OUT="$W" python3 -IB tests/test_fox_audio_menu.py -v
nice -n 15 python3 -IB "$M/compile.py" "$ORIG" "$W/menu" "$W/target"
```

[主机回放](../tests/test_fox_audio_menu.py)需要 GCC、C++17、Linux ALSA 头、ASan 与 UBSan。若只有菜单，执行中间的回放命令即可。回放编译实际的选择、指令与等待代码，替代 OrangeFox 的页面服务、ALSA 设备和目标启动程序。临时子进程经真实 Unix 套接字核对选中的控制描述符。没有启动恢复系统或扫描实物。

## 证据和限制

- `out/rec-audio-menu/check.log` 覆盖未显示完整内容、翻页、查询中返回、空闲超时、远控、熄屏、录屏、预检失败、防重复交付、拔出、拒绝、脚本返回 72、设备失效和普通入口。实际接收端沿用 [AUDIO-13](REC-AUDIO-WORK.md) 与 AUDIO-14 的离线证据。
- `menu/audio-menu.json` 和 `receipts.log` 核对 14 个原菜单输入、24 个投影文件和 11 个启动器输入。与回放共用的六个界面文件摘要吻合。沿用投影脚本 `8dba9736`、AUDIO-13 接收端 `8f7dae1b` 和 AUDIO-12 桥 `17437cd3`。
- [定向编译](../tools/boot-menu/audio-work/menu/compile.py)用 Clang 虚拟文件覆盖，只编译 `gui.cpp`、`pages.cpp`、`text.cpp`、`action.cpp`、`local.c` 和 `socket_utils.c`。为普通 ELF 部分链接去掉 ThinLTO 和调试路径，保留目标与警告检查。`target/compile.json`、`target.log` 和 `target/audio-menu.o` 记录 AArch64 可重定位对象，摘要前缀 `7a945dd1`。两个新增 C 对象另换目录编译后摘要一致。
- 还需把新的 `gui/Android.bp`、源码、主题和 `/system/bin/yudi-recovery-audio.sh` 纳入受控恢复镜像构建，重新配对播放端、显示桥和启动清单，验证最终链接、界面布局、真实滑动、Android shell 描述符、策略、CoreAudio 发布以及插拔和退出。此次没有运行完整 Soong、刷写、改权限或启动实机。停止选择整套实验构建即可保持原配套。
