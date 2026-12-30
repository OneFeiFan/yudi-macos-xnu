# yudi 实测与复现索引

**2026 年 12 月 30 日 · [原生桌面与控制台同步](../tools/gpu-native/launch/README.md)**　开发分支的原生显示链已进入桌面。首次组合负载在宿主日志写入时中断。用 `python3 -IB tests/test_gpu_console.py` 核对投影后的真实写入函数，须覆盖跨 CPU 分段、行满边界、过滤、提示符及日志阻塞时的并发写入。用[验收工具](../tools/guest-tests/accept/README.md)核对屏幕、共享帧、窗口及完整组合负载。原生候选仍在本地验证，未发布。下方旧版本用于查阅历史记录。

**2026 年 12 月 20 日 · 小米 Pad 6 Max 14 · Android 16 · macOS 27.2**

安装桌面请从[安装指南](INSTALL.md)开始。下面的 OpenGL 代码供独立实验，普通安装仍选用 `legacy`。所有实机记录都来自已有配套开发环境和独立工作盘。glmark2 已连续完成 33 项，检测到软件回退。全新系统盘首次安装、新版 B13 连续压力验收和 glmark2 全程硬件跑分仍待完成。

**2026 年 12 月 29 日 · [独立启动源码归档](KERNEL.md#独立启动源码对照)**　[橙狐](https://github.com/OneFeiFan/device_xiaomi_yudi/tree/8128b3673b7e993a94ce106b0fc2599ecc3f7f77/macos)中 19 个文件的改动可从固定基线重放。装机镜像的 8 个模块和 18 项配套摘要分别与设备树及构建清单一致。[实机 FKI](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1) 的原始导出脚本与 `host.py` 生成的四项改动匹配 [fit.json](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1/patches/rec-fit)。开发分支另存，未重编整套镜像或重新刷机。

**2026 年 12 月 28 日 · [独立桌面 4aa986db 与无线联网](REC-WIFI-CONNECTION.md)**　实机从橙狐进入桌面。macOS 自带 Wi-Fi 可以扫描，原生关联和切换未通过。单独实验中宿主连上开放热点，macOS 通过默认接口 `en0` 访问 HTTPS 返回 200。租约修正在运行时临时加载。Preboot 修正已启动，关机未验收。该组合尚未作为默认安装或升级包发布。

**2026 年 12 月 28 日 · [独立桌面 6e4ab088](REC-JOINT-HOME.md)**　已更新 A 槽橙狐和运行包。重启后六个组件匹配，启动预检通过。已从菜单进入 macOS 桌面。宿主能扫描，访客 Wi-Fi 接口未就绪。[首次注册修复](REC-WIFI-BSD.md)已在实机恢复 en2。[无线介质修正](REC-WIFI-MEDIA.md)已让 `airportd` 识别 `en2`。[控制器能力查询](REC-WIFI-CARD.md)已在实机恢复默认接口和开启状态。[信道与工作模式修正](REC-WIFI-CHANNELS.md)已上机，系统识别 22 个信道，原生设置页显示附近网络。[第五版](REC-WIFI-PRIVATE.md)在实机通过私有地址设置，关联仍返回未就绪。[第六版](REC-WIFI-SEGMENTS.md)实机已观察到跨段命中，仍有入网请求被系统取消。

**2026 年 12 月 28 日 · 配套维护**　实机已[隔离失败的上一启动项](REC-JOINT-RESCUE.md)，运行了[内存预检](REC-RAM-PROFILE.md)。[文件助手](REC-TRANSFER-CONTINUITY.md)已随橙狐分发，真实传输待验收。[小内存模拟](REC-COMPACT.md)和 [GPU 预分配实验](REC-HEADROOM.md)均未启用。

**2026 年 12 月 28 日 · [独立桌面合装与内存回收](REC-JOINT-DAY.md)**　实机 e7f4e3b6 已进桌面，8 核、8 GiB，越过两次宿主内存耗尽的复位点。干净源码配合私有组件重新生成的 315 个文件与实装配套逐项一致。请先看恢复顺序。

**2026 年 12 月 27 日 · 橙狐独立启动**　[双路显示和触控版](https://github.com/OneFeiFan/yudi-macos-xnu/tree/6a495b8)在实机完成桌面全屏和左右触控确认。新版橙狐 `c0a252e3…` 已完成接线启动，macOS 27.2 经本机 QCA6490 连接临时免密热点并成功访问 HTTPS。[复现步骤和限制](DUAL-BOOT-STUDY.md#独立模式联网)列明了手动校准通知和未验收项。

**2026 年 12 月 28 日 · [独立启动与恢复候选](REC-SESSION-SAFE.md)**　无线初始化、停止请求记录和回退保护已装入同一套候选。真实归档与橙狐镜像的隔离升级、恢复通过。平板未更新。

**2026 年 12 月 28 日 · [A 槽实机合装](REC-COMPLETE.md)**　`b547db48` 已启动桌面，访客读到 8 核和 9 GiB。采集后设备回到 Android，原因待确认。上一启动项存在首帧前故障，请先看恢复说明。

**2026 年 12 月 28 日 · 唤醒后继续工作**　[键盘与无线配对](REC-WAKE-JOINT.md)已通过离线切换和恢复。[USB 音频与输入](REC-WORKDAY-AUDIO.md)中的独立音频未部署。[供电恢复](REC-WORKDAY-POWER.md)已随合装包安装。

**2026 年 12 月 28 日 · 离线升级与恢复**　[内存候选启动与回退](REC-FIT-START.md)、[关机取证运行包](REC-HALT-KIT.md)、[断线与续租处理](REC-WIFI-RETURN-PATH.md)和[工作盘维护副本](REC-GROW.md)分别验证。四项不能当作已联合部署的版本。

**2026 年 12 月 28 日 · 独立启动配套**　实机 8 个 vCPU 运行，16 GB 机型交给 macOS 7616 MiB。后续四项分别完成离线验证，尚未在平板上联合运行。参见[补充分配内存](REC-FIT.md)、[关机异常取证](REC-HALT-TRACE.md)、[工作盘容量与恢复](REC-RESIZE.md)和[原生无线菜单](REC-WIFI-NEXT.md)。

**2026 年 12 月 28 日 · 无线实验**　[独立启动自动加载](DUAL-BOOT-STUDY.md#独立启动时自动加载无线)和板载地址文件读取已通过冷启动验证。实机访客扫描返回 9 条，授权的免密热点间已做过底层切换。macOS 仍用以太网，晚连接有过手动续租。新无线状态和提前提供本地租约的版本只做了离线验证。[原生菜单](DUAL-BOOT-STUDY.md#原生-wi-fi-菜单的可行性)尚未验收。

**2026 年 12 月 28 日 · 联合候选**　[橙狐、宿主输入桥和访客驱动](REC-JOINT-INPUT.md)已完成离线配对与增量恢复演练。此候选未上机。新编译或本地产出的配套镜像可直接导出安装目录，已验证重新准备的源码与现有镜像匹配，整树重编仍待验证。[原生无线](REC-WIFI-LIFECYCLE.md)可在离线回放中取得当前站点地址，系统无线菜单、数据收发和切换待验。

**2026 年 12 月 28 日 · 开机到联网**　[本机选择一个开放热点](REC-WIFI-MENU.md)已完成本地橙狐链接与配对，含[预扫描](REC-WIFI-OFFERS.md)、[访客延迟识别、续租和一次授权](REC-WIFI-LIFECYCLE.md)。实机菜单、关联和联网未验。另有[休眠后消除旧笔触和音量键状态](REC-INPUT-RESUME.md)与[首次领取访达助手](REC-FILES.md)的独立离线候选，未装入该镜像。

**2026 年 12 月 28 日 · 工作接续**　[文件与热点同时选择](REC-COMBINED.md)和[输入唤醒](REC-INPUT-RESUME.md)已分别配对、回放切换中断和恢复。合成文件上传跨两次断网恢复，普通 TCP 同时收发。[电源状态](REC-POWER-WAKE.md)单独完成宿主和访客链接。尚未实机验收。

**2026 年 12 月 28 日 · 首次使用和电量**　[领取访达助手](REC-ONBOARD.md)与[电源、无线联合构建](REC-POWER-WAKE.md)已在本地生成配套镜像并演练更新恢复。[时间核对](REC-CLOCK-RESUME.md)、[桌面确认选网](REC-DESKTOP-WIFI.md)和[USB 音频切换](REC-AUDIO-LAUNCH.md)是独立实验。确认器、音频选择和时间工具都没有默认安装，本批均未实机验收。

**桌面确认与文件完整性**　[桌面确认器与电源联合配套](REC-WIFI-UI.md)已联编并离线演练回退。[访达收件修复版](REC-FILE-SAVE.md)可检测目录移动、文件被替换及内容改变，未实测 APFS 突然断电。[USB 输出选择](REC-AUDIO-MENU.md)仍处于独立交叉编译阶段。

**首次领用与日常接续**　[首次领取的助手](REC-FIRST-SAVE.md)已经包含保存确认，离线完成领用、收件、重开和升级回退。另有两项独立实验。[换网](REC-WIFI-SWITCH.md)回放了主动断开、清退旧租约后再确认另一个热点。[音频与唤醒](REC-AUDIO-JOINT.md)验证了合成音频传输期间的输入和电源事件。两项实验尚未进入启动包，均未实机验收。

**首次进入桌面**　可[离线领取 Wi-Fi 确认器](REC-DESKTOP-FETCH.md)。[双热点选配包](REC-SWITCH-DELIVERY.md)已同时接入[访客旧扫描失效](REC-WIFI-SWITCH-GUEST.md)和[宿主延后扫描](REC-WIFI-SWITCH-DRAIN.md)，离线配对、模拟切换及中断恢复通过。真实换网待验。

**外出办公**　[低电量](REC-STORAGE-DAY.md)与[宿主低空间](REC-STORAGE-HOST.md)提醒、[键盘同帧组合键](REC-KEYBOARD-DAY.md)、[九驱动音频配套](REC-AUDIO-DESKTOP.md)、[CoreAudio 插件](REC-AUDIO-HAL.md)和 [USB 唤醒后恢复](REC-AUDIO-RESUME.md)各有离线候选。尚未并入换网包或实机验收。

**配套候选**　[原生无线队列与报告器](REC-WIFI-QUEUE.md)已离线联编，控制器注册和联网未验。[首取低空间助手](REC-STORAGE-FIRST.md)已离线验证八件包。[访客余量](REC-GUEST-SPACE.md)单独核对。这两项都未加入实机包或八核包。

**独立模式**　16 GB 设备已用[动态内存](REC-MEMORY.md)和[四核调度](REC-CPU.md)从橙狐启动到桌面，当时实收 7936 MiB。[八核与定向回收](REC-CAPACITY.md)已实机启动，8 核均有执行进展，内存实收不变。[分配终止诊断和小块补充](REC-ALLOC-READBACK.md#实机对照)均已实机启动。连续分配不足，小块新增 0 MiB，保留原容量。[中文环境](REC-LOCALE.md)、[键盘](REC-KEYBOARD.md)、[手写笔](REC-STYLUS.md)与[不依赖 ADB 的启动记录](REC-OFFLINE-RECOVERY.md)可按各自说明复现离线检查，实际使用待验。[会议音视频](REC-CONFERENCING.md)完成了合成 PCM 接收、上游写入回调和模拟 USB 播放，真实声音和相机仍待打通。

**独立启动候选**　[橙狐早期采样](REC-MEMORY-WINDOW.md)区分默认 CMA 和设备专用池。[分组小块分配](REC-EXTENTS.md#实机结果)已用 `1b570cd7` 进入八核桌面，实收 7616 MiB，小块补充 0 MiB。[布局](REC-LAYOUT.md)与[保留首段](REC-ANCHOR.md)仍在离线实验。[原生无线](REC-WIFI-QUEUE.md)单独配对，未装到实机。

**离线办公与恢复**　[简体中文优先](REC-LOCALE.md)支持把已有简体选项移到首位和安全撤销。[时钟采样](REC-CLOCK.md)区分时区差异、唤醒停走和同源偏差。缺少独立时间参考时只能判断相对偏差。实机访客与宿主时间戳吻合，时区相差八小时。手动运行 Build public components 还会用固定上游提交单独回放音频写入，常规安装不启用音频。

**2026 年 12 月 28 日 · 退出与恢复**　旧运行包关机时触发[访客崩溃](REC-HALT.md)，已保留失败记录，[释放残留宿主资源](REC-HOST-RELEASE.md)后返回橙狐。关机修复未通过实机验证。桌面 Data 卷仅余约 2.50 GiB，[跨卷剩余空间提示](REC-STORAGE-SPACE.md)为离线候选。

**2026 年 12 月 28 日 · 离线恢复**　[查看记录与恢复上一启动项](REC-OFFLINE-RECOVERY.md)和[低电量、空间与写入保护](REC-STORAGE.md)已进入增量构建的橙狐。独立装配与源码装配的归档内容一致。菜单、真实断电和远端构建待验。另有两套独立实验，分别验证[无线收发权交接](REC-WIFI-LIFECYCLE.md)和[音频共享页及访客驱动链接](REC-CONFERENCING.md)。两者均未进入默认包，不能据此认定原生 Wi-Fi 菜单或扬声器可用。

**2026 年 12 月 28 日 · 无线配套与办公**　[内置无线组件的装配流程](REC-JOINT-INPUT.md#新版安装包)已在本地用真实模块与 WPA 验证。普通安装仍保留原模块和系统 KC。[原生 Wi-Fi 队列](REC-WIFI-LIFECYCLE.md)、[电量与空间通知](REC-STORAGE.md)和 [CoreAudio](REC-CONFERENCING.md)是三个独立实验，未进入此安装包。远端 Actions、通知权限、原生换网和实际声音仍待验。

**2026 年 12 月 28 日 · 单文件交换**　[菜单与安装包配对](REC-FILES.md#文件菜单联合装配)已完成本地增量链接、镜像回读、ARM64 双向传输与撤销回放。相对上一无线包复用 75/79 项，离线切换和恢复通过。访达助手需另行放入 macOS，未做实机收发。另有[无线重匹配与续租](REC-WIFI-LIFECYCLE.md)和[USB 声卡重插](REC-CONFERENCING.md)独立实验，均未进入此镜像配套。

**2026 年 12 月 28 日 · 本机恢复与日常操作**　[私有配套](REC-JOINT-INPUT.md#复用同一台设备的私有配套)用相同下载目录在本地从原安装记录和私有目录分别装配，归档的 93 个文件及目录逐项一致。只有原始记录、固件和输入匹配时才可复用。[原生 Wi-Fi 收包](REC-WIFI-LIFECYCLE.md)、[USB 播放端](REC-CONFERENCING.md)和[单次文件交换](REC-FILES.md)各有独立离线用例。三项均未在本机恢复包中启用，未验证平板上的系统菜单、实际出声或访达传输。

**2026 年 12 月 28 日 · 纯触控工作流**　[无实体键盘登录](REC-KEYBOARD.md#没有实体键盘时登录和输入中文)已把机身音量加三按接到 macOS 无障碍快捷键，离线验证到访客键盘报告。新镜像的 11 个关键文件中，仅原生显示和输入程序有变化。两个版本的[配套检查](REC-JOINT-INPUT.md#刷入前确认镜像和启动包配对)、交叉拒绝、临时目录增量切换和中断后恢复通过。尚未刷入，未确认实体按钮、真实无障碍键盘和中文选词。

**独立办公实验**　[Wi-Fi](REC-WIFI-LIFECYCLE.md)的离网回放覆盖了旧回执和原有宿主连接保护。原生网络接口延迟出现时，实验驱动会等待最多两秒并检查系统是否已启用该接口。[文件传输](REC-FILES.md)已把收发双方接入同一套隔离网络回放。[音频](REC-CONFERENCING.md)完成实际回调到模拟 USB 播放的两进程测试。这些实验不随输入镜像启用。仍需验证实际热点、用户选择授权、文件落盘和音频设备。

**首次登录与切换场景**　橙狐可选的中英文提示页与原有无障碍快捷键一起生成。[访达首次设置](REC-LOCALE.md)可以单独打包，测试覆盖中文偏好首选、还原、取消与写入失败。[无线接管](REC-WIFI-LIFECYCLE.md)在同一 ARM64 网络进程复现第二个客户端占用 DNS 地址，并用独立租约段修复。队列回放覆盖旧网卡上下线。[文件选择与撤销](REC-FILES.md)使用相同租约配置。[音量和静音](REC-CONFERENCING.md)走 HAL 属性和模拟 USB 回放。上述能力仍需实机验收。后三项为单独的开发实验，没有加入启动镜像。

手动运行 `Build public components` 会在固定的上游源码上回放音频。独立启动的输入程序在常规构建中另编快捷键变体，默认版本不启用。手动运行 `Build yudi installation kit` 并选择 B13 和 `fki-loans-v1` 时，装配步骤复用本次构建的无线依赖进行文件交换回放，临时程序不进入安装包。本次只在本地核对流程，远端结果待确认。

## 按结果选源码

链接指向当时的源码组合。选择一行，在对应提交的源码目录内按该版本说明构建。同一行的命令、驱动、宿主库和内核应配套使用。较早的提交不含本页和新增的离线检查入口。

| 可复现范围 | 源码和操作 | 验收依据与限制 |
| --- | --- | --- |
| B13 备份副本安装、原地升级、停机后回退 | [688268e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/688268e6345e746e049bb5c411465898696ecf05) · [安装包构建记录](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/50527972505) · [安装步骤](B13-DELIVERY.md) | 已有 FKI 和 Anland 的实机通过。运行中回退遇到过关机崩溃。 |
| 关机、四核调度、按序交付和 M2V 批次 | [de14444](https://github.com/OneFeiFan/yudi-macos-xnu/tree/de144447a757a7d141cd7226a64cce33cc6d946b) · [批次检查](GPU-B13.md#m2v-绘制批次) | 关机修复后两次观察到关机期的栈快照请求被拒、APFS 卸载和正常退出。批次比对通过，变更后的浏览器和视频证据分两段采集，不能合算连续通过或帧率收益。 |
| B13 系统堆分配与显示模块分工 | [6c291df](https://github.com/OneFeiFan/yudi-macos-xnu/tree/6c291df34ae02303e458d990c0347a9600d0fb14) · [设备要求](B13-DELIVERY.md#新版-b13-的设备要求) | 在 Android 上运行 `video-group-check --system`，三份 27,672,576 字节缓冲同时持有并释放。该用例未覆盖视频解码、GPU 导入或新版模块整机验收。 |
| Freedreno 直连、系统 CGL 与可见窗口 | [c0ec62c](https://github.com/OneFeiFan/yudi-macos-xnu/tree/c0ec62c112d2d91521abb5aa3aeeed2dc47400b9) · [构建与像素检查](../tools/glmark-native/freedreno/README.md) | 两条路径的像素与 KGSL 记录见下文。窗口 `build:use-vbo=true:duration=25` 单项 594 帧，1,783 笔提交均完成。 |
| glmark2.app 和纹理采样 | [0a9de4e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/0a9de4e297a8c9afa27ccf81a289655645353def) · [应用构建](../tools/glmark-native/freedreno/README.md#macos-窗口应用) | 菜单可见，33 个默认条目、136 份素材通过校验。nearest、linear、mipmap 三项像素验证通过，各有 5、5、6 笔 GPU 提交完成。 |
| 高度贴图、桌面包复建、回退识别 | [929e26e](https://github.com/OneFeiFan/yudi-macos-xnu/tree/929e26ee5e0902c6e229e36b2d9adedf81b20277) · [两份归档摘要](../tools/glmark-native/freedreno/desktop-20261220.sha256) | `bump:bump-render=height` 单帧验证通过，5 笔提交完成。窗口包与命令行包从干净源码复建一致。回退识别使用日志样例验证。 |
| glmark2 完整窗口运行 | [e1d75a9](https://github.com/OneFeiFan/yudi-macos-xnu/tree/e1d75a9b7a905d1c7fdbb7c8352922327999b535) · [实机记录与复现](GLMARK2-20261220.md) | 33 项连续完成，原始分数 29。第 19 项降至 5 FPS，第 21 项触发软件回退。 |

需要某次历史源码时，可以在本分支的完整检出中导出该提交。下面的例子只生成构建输入，保留现有工作区。

~~~bash
set -eo pipefail
rev=0a9de4e297a8c9afa27ccf81a289655645353def
dest=$(mktemp -d)
git archive "$rev" | tar xf - -C "$dest"
printf '源码目录 %s\n' "$dest"
~~~

## 不接平板的复现

本轮新增用例可在仓库根目录执行。可选的私有输入和 ARM64 工具验证见上面的专项说明。

```bash
for t in packaged restore storage storage_sync audio_owner audio_kc; do
  python3 -B "tests/test_fox_$t.py" -v || exit 1
done
python3 -B tests/test_fox_wifi.py RecoveryWifi.test_xnu0_handoff -v
```

[橙狐内独立启动](DUAL-BOOT-STUDY.md#在橙狐内独立启动)覆盖设备补丁、菜单、双缓冲原生消费者、B13 启动条件和停机交接。ARM64 静态显示端已编译，真实 Anland 生产端与消费者通过跨进程协议测试，KMS 和触摸使用模拟输入。2026-12-27 已完成整树构建。100 MiB 的 v4 Recovery 不带内核，设备树测试密钥验签、解包内容与 ZIP 一致性检查通过。尚未在平板验证启动、解密、真实显示与停机。

**2026 年 12 月 29 日 · [Adreno 索引绘制](../tools/gpu-b13/direct/README.md#索引绘制实机记录)**　实机独立进程在同一 DMA-BUF 上切换 16 位和 32 位索引。取消不改写目标，两个不同尺寸的画面全部通过，6 份授权归还。新工作进程 `5c530ba4` 只在独立用例加载。桌面的顶点和片元缓冲绑定、深度模板状态和部分请求仍有缺口。

**2026 年 12 月 29 日 · [共享环上的 Turnip 实验](../tools/gpu-b13/direct/README.md#橙狐下的双进程实机用例)**　独立环在平板上完成两帧绘制，共 6,178 像素和三份 DMA-BUF 的释放通过。橙狐已用增量包启动，普通桌面保留 B13。独立 arm64 测试程序把真实 XnuCpuMetal 代码链接到 macOS 进程，原系统插件未替换。修正读端同名方法合并后，同一 IOSurface 的两帧在 CPU、GPU 上逐像素通过，6 笔数据映射均已解除。写端常驻回收、[桌面命令覆盖](../tools/gpu-b13/direct/README.md#桌面命令缺口)和整套压力未验收。

**2026 年 12 月 29 日 · Adreno 730 直连**　[独立 KGSL 用例](../tools/gpu-b13/direct/README.md#独立-kgsl-用例)修正 Turnip 的顶点输出打包后，实机用两个 Metal AIR 程序完成两帧写入和采样，4 次提交、6 次绘制、两份缓冲归还，逐像素及填充校验通过。KGSL 故障计数不变，重置计数增加 1。测试程序不使用宿主命令环。对应服务端已链接，真实 macOS 窗口、共享单拷贝和整套压力验收仍待接入。

[跨进程采样用例](../tools/gpu-b13/direct/README.md#跨进程采样用例)将真实 Metal AIR 的顶点和片元程序用于 B13 双进程模型。软件 Vulkan 校验 4 帧共 10,988 个像素，覆盖 320 → 384 字节行距、偏心区域、同一帧的两个编码器共用一次上传和一次提交，以及第五帧内容改变后的拒收。管线与通道均按插件的 8 槽布局发送，只有第一个槽有效。写方和读方在围栏完成后分别计到 5 次和 4 次提交。5 份缓冲按原文件身份交接并归还。保留[离线 SPIR-V 对照](../tools/gpu-b13/direct/README.md#片元纹理采样)。没有使用真机 IOSurface、ARM64 最终服务或 Adreno，此路径尚未替换桌面的 B13。

[同一通道多次绘制](../tools/gpu-b13/direct/README.md)用 3 条管线完成 6 次绘制、1 次实际提交和 1 次取消。72 个软件渲染像素和行尾填充符合预期。输入为离线生成的 SPIR-V。正常卸载软件驱动时泄漏检查报告 240 字节，保持驱动映射到进程结束时检查通过，归属未定。后续 ARM64 服务端已重新链接，包含采样和连续编码器支持。

[橙狐一次性启动与宿主预检](DUAL-BOOT-STUDY.md#橙狐一次性启动实验)提供固定版本的菜单补丁、可选模块、离线用例和单文件 Android 编译检查。已用模拟系统服务和帧日志验证重启请求、分段预算、工作盘校验、单次消费和本次共享帧识别。未编译完整 recovery，未验证设备解锁与实际启动。

[双进程窗口交接](../tools/gpu-b13/direct/README.md#验证跨进程领取)沿用插件交接头文件和原 B13 授权。软件模型完成五次同一内存交接，四次输出正确，最后一次在代次不变时故意改动像素，接收方拒绝。13 份映射均解除。独立 ARM64 服务端已链接。真实 IOSurface、Adreno 呈现和完整桌面功能仍未验收。

[Turnip 直接录制实验](../tools/gpu-b13/direct/README.md)用 B13 客户端生成三角形列表，限定条件下共享环发布量从 144 降到 64 字节。可复现源端合并、拒绝路径和 ARM64 链接。保留 Mesa Vulkan 内部接口，尚无实机像素或帧率结论。

同一实验的 [Metal AIR 路径](../tools/gpu-b13/direct/README.md#metal-编译与跨进程交接)已用实际 AIR、B13 客户端和 CPU 软件 Vulkan 绘制验证。跨进程共享缓冲的 2,747 个 BGRA 像素、行尾和页尾均通过，丢失完成回执时禁止交接。ARM64 已链接 Turnip KGSL。实机 DMA-BUF、Apple metallib、IOSurface 和桌面接入仍待验证。

[B13 服务端绘制实验](../tools/gpu-b13/direct/README.md)使用现有共享环、客户端和 `server.c` 的绘制子集。两个进程的离线用例取消一次、完成两次，验证 6,178 个像素和行尾填充。完成后无待处理授权。软件驱动验证流程，ARM64 链接检查符号。未替换默认桌面。

[FKI 分段内存与 GPU 借页实验](FKI-EXTENTS.md)包含 8、12、16 GiB 模拟预算、地址空洞、B13 提交、围栏、异常退出和归还检查。运行 `python3 -B tests/test_fki_extents.py` 和 `python3 -B -m unittest discover -s tests -p test_candidate_binding.py -k paired_loan -k mixed_memory -k budget` 可复现离线用例。借页仅覆盖受限的页对齐缓冲，默认关闭。三档容量均未实机验收。

[实验安装包](FKI-EXTENTS.md#从-actions-构建配套实验包)从同一组选项生成模块、KC 材料与 B13 宿主。`python3 -B tests/test_fki_workflow.py` 检查参数传递和发布隔离。`python3 -B tests/test_fki_extents.py -k budget_to_loader` 把 27 组内存预算交给真实分配器，用模拟 FKI 测 162 次申请与归还。未在 GitHub 上触发本轮构建。

从本分支的 [Build public components](../.github/workflows/ci.yml) 下载同一次运行的 `yudi-source`，解压外层 ZIP。也可从干净 Git 提交运行[源码导出](SOURCE-RELEASE.md#从导出包构建)。以下命令从含 `SHA256SUMS` 的目录开始。使用 Ubuntu 24.04，安装工作流所列依赖，准备 Python 3、C/C++、Rust、patch 和 GNU 构建工具。

~~~bash
set -eu
sha256sum -c SHA256SUMS
work=$(mktemp -d)
tar xzf yudi-source.tar.gz -C "$work"
cd "$work"
python3 -B tools/build.py verify
python3 -B -m unittest discover -s tests -v
bash tools/gpu-b13/check.sh
bash tools/check-reproduction.sh
python3 -B tools/build.py components --output "$work/out"
~~~

- [离线检查](../tools/check-reproduction.sh)验证 B13 输入、[等待和提交归因](../tools/gpu-b13/ROUTE-COST.md)、软件回退提示以及三组内存内 DHCP 应答。等待候选只在模拟的已完成请求中少发一次 32 字节请求和 24 字节回复，桌面未启用。
- [双缓冲模型](../tools/glmark-native/freedreno/direct/README.md)核对四帧像素、行尾填充、归属和释放。16 + 16 字节指环上的每帧控制信息。实机直连窗口、IOSurface 导入和屏幕零拷贝均未验证。
- [模块状态](MAGISK.md)的 `version.sh --status` 已在设备上读取到共享单拷贝状态。WebUI、[启动时 DNS 选择与时区同步](DEVICE-KIT.md)仅做了脚本或模拟检查。访客联网默认关闭，时区同步需用户主动执行。看测试输出时单独记录 `skipped` 项。

## 在平板上区分两条 OpenGL 路径

先按[实验环境](../tools/glmark-native/freedreno/README.md#构建)准备固定版本的 Mesa、B13 运行库、配套开发固件和 SDK。归档不含 Apple 系统盘、SDK、开发固件或用户会话。先留好恢复套件，核对已加载的配套并启动[首故障采集](B13-DELIVERY.md)。每次都要保存对应的宿主日志、访客输出和 KGSL 事件。

1. **直连最小用例**。按[最小实验](../tools/glmark-native/freedreno/README.md#最小实验)运行 `./fd-client --mesh`。336 字节请求通过 XnuDrm v4 共享环到 EGLDevice 和 Freedreno，响应 32 字节。实机 FD725 上四个像素正确，6 笔 KGSL 提交完成，关闭后无残留 KGSL 句柄。该用例无需 Metal、M2V 或 Vulkan，只画离屏图元。
2. **系统 OpenGL**。按[实验性系统 OpenGL](../tools/glmark-native/freedreno/README.md#实验性系统-opengl)运行 `./cgl-legacy --apple-metal`。兼容模式经 AppleMetalOpenGLRenderer、XnuCpuMetal、M2V 和 Turnip 绘制。内外四个像素正确，7 笔 KGSL 提交完成。Core 配置仅验证了上下文创建。
3. **可见 glmark2**。兼容模式通过后，按[窗口构建](../tools/glmark-native/freedreno/README.md#构建-glmark2)和应用构建步骤生成两个压缩包。使用上游 2023.01 的场景和计分，附带本项目的 CGL 平台和深度帧缓冲适配。窗口每帧用 `glReadPixels` 读回并经 AppKit 显示。共享单拷贝只指桌面合成后的上屏段。

在当前源码根目录对照两份归档。`build` 需指向包含 `--window` 版命令行包和应用包的同一构建目录。

~~~bash
build="$PWD/out/fdgl/glmark-build"
s="$PWD/tools/glmark-native/freedreno"
(cd "$build" && sha256sum -c "$s/desktop-20261220.sha256")
tar xOf "$build/glmark2-app.tar.gz" glmark2.app/Contents/MacOS/glmark2 | sha256sum
~~~

实机应用主程序的 SHA-256 为 `4ec48f9309040702fa65e981a2b572eb201bc47872ddc5c25e1c7f91719de7d2`。使用其他工具链时另存摘要，再核对实际加载的版本。用桌面用户在已解包的命令行套件目录中选择所需单项。

~~~bash
./run-glmark2.sh window --validate -b texture:texture-filter=nearest
./run-glmark2.sh window --validate -b texture:texture-filter=linear
./run-glmark2.sh window --validate -b texture:texture-filter=mipmap
./run-glmark2.sh window --validate -b bump:bump-render=height
~~~

**未通过的场景**。`ideas` 的 M2V 片元翻译失败并报告软件回退。`shadow` 能显示阴影和地面，马身缺失。两项均不计入硬件通过结果。窗口帧数、部分场景和分段采集均不足以给出全套分数。
