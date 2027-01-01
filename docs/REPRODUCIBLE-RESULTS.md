# yudi 实测与复现索引

查当前入口用[组件状态](CURRENT.md)。本页只记录能改变使用或交付决定的结果。每个结论只适用于列出的版本和条件。

## 26B123 开发基线 · 2027 年 1 月 1 日

**当前实机。** 16 GiB yudi，橙狐 `55739d3c`、`boot_a 95e949c6`、KC `8942416e` 与 `xnu.ko 8e30c5ec`。八核分组桌面 `880251d5` 更新到 `aaa9218a`，WindowServer 加载 TurnipMetal `c040d282`，[组合验收](../tools/boot-menu/panel/README.md#组合验收-cc0101a)完成。恢复时先用单用户包还原 `c88a666a` 再切换原八核包，详见[驱动迁移](../tools/gpu-native/launch/README.md#更新现有直显桌面的编译缓存)。

**性能与范围。** [设置实测](../tools/bench/settings/README.md)确认显示器扩展跨进程读回 3 个编译结果，重开页面仍需 2033 ms。首次打开未显示稳定提速。[连续解码](../tools/bench/vidc/README.md)分别验证 8 个独立 HEVC 帧和 8 张 HEIC 图像。未安装系统级解码扩展，系统设置、Safari 和 4K 验收播放器均未据此确认硬解。

**分段内存基线。** 16 GiB yudi 从橙狐 `55739d3c` 启动 `boot_a 95e949c6` 与[直显包](../tools/boot-menu/panel/README.md) `kit-1579ce06ba0c66a7`，KC `8942416e` 进入桌面。FKI 与 `hw.memsize` 确认[分段池](../tools/boot-menu/memory/exclusive/README.md#固定-linux-的份额)共 13,696 MiB。橙狐退出阶段宿主可用内存净增 298.2 MiB，ADB 可用。实测接电时菜单栏显示 100%，用户确认实体亮度键能调光。系统睡眠后用 Shift 唤醒，解锁后终端可用。[睡眠延迟与时间线](REC-BATTERY.md#平板实测与待办)已留档。回退使用 `boot_a ca17d858` 与 `kit-c7324aa32b3ab677`。

**无线网络。** 同一版本下，[WPA2 个人版](REC-WIFI-NATIVE.md#wpa2-个人版关联失败)在 `en2` 关联时返回 `-3903`。宿主临时连接同一网络后，访客 `en0` 访问 Apple 联网检测页返回 HTTP 200。

**此前的直显装配底包。** 16 GiB yudi 采用[精简宿主](../tools/boot-menu/memory/exclusive/README.md#精简宿主更大的池)，`boot_a ca17d858` 与 `kit-a04be911459f16a0` 配套。FKI 预留和交付均为 13,184 MiB，保留 48 MiB 转储区。橙狐退出后，宿主可用内存净增约 247 MiB，ADB 重连，26B123 显示锁屏，Finder、Dock 和 WindowServer 已运行。无线驱动和固件就绪，未复测联网。早期 12,608 MiB 配套记录见[当前架构](CURRENT.md#26b123-开发基线)。

## 26B123 开发基线 · 2026 年 12 月 31 日

**原版橙狐实测。** 16 GiB yudi 沿用 [OrangeFox 独占构建](../tools/boot-menu/memory/exclusive/README.md#独占构建的变更)的 boot_a `2ec1b2c8`。FKI 交接 12,608 MiB 连续内存。桌面包 `kit-402d47011376315b` 使用 XNU `86427bc2`、KC `a7765cd0` 和显示程序 `805cb6d1`。其余组件见[开发清单](../manifests/native-components.json)。该轮普通 Android 只验证了模拟启动分支。

- [原生指针与组合验收](REC-TRACKPAD.md#组合验收)已完成。触控板移动和停止时均可见。Safari 150 运行 240 秒，动态锁屏、静置和解锁后再运行 90 秒。两次前台 4K 播放各 22 秒，第二次与 WebGL 重叠。页面错误为零。告警、被遮挡的无效播放和补测范围见原记录。
- [橙狐退出后](../tools/gpu-native/launch/README.md#启动后退出橙狐)宿主可用内存净增 257.66 MiB，电脑端确认 ADB 可用。[内存压缩和解压](UPSTREAM-PORTS.md#0034-内存压缩)已在同一内核的早期包实测。
- 此前已验证[开放网络](REC-WIFI-NATIVE.md#当前证据)、[键盘盖](REC-KEYBOARD-COVER.md#实测与限制)和[焦点笔回连及画圈](REC-STYLUS.md)。[蓝牙面板同步](REC-BLUETOOTH.md#焦点笔回连)、加密热点和应用内压感仍待验证。

**早期独立盘。** [66 层新盘](BUILD-IMAGE.md)经 Preboot 展开、单用户驱动安装和访客服务准备后，`kit-4226137e145a7847` 已[冷启动到 Finder](../tools/gpu-native/launch/README.md#独立盘冷启动)。WindowServer 加载了主驱动和编译插件，面板交互正常，记录到 217 个共享帧，宿主上传为 0。另一个包 `kit-269defe5864e46fa` 在恢复盘独立副本上启动成功。

当时实机包的 17 项摘要、内核及扫描接口与当时的配方一致。后续加入键盘盖控制程序及脚本，开发清单共 19 项，另有 55 项共享文件。核对打包入口时复用了同轮构建输出。完整组合负载、网络功能和正式三仓配套分别记录，不能从桌面启动推断。

## 原生桌面 · 2026 年 12 月 30 日

主仓 `371ba5b2e24e` 记录[三仓配套](KERNEL.md)，渲染和启动修复见 `b0ff06389c29`。实机运行包 `kit-27517be01ebde929` 使用 OrangeFox、YudiGpu 与 TurnipMetal。后续本地构建工作与实机安装分开记录。

| 项目 | 已有证据 | 尚未证明 |
|---|---|---|
| 桌面与渲染 | [原生运行包](../tools/gpu-native/launch/README.md)进入桌面。Safari 150 持续 240.06 秒，页面 3083 帧，WebGL 1965 帧，报错 0。两窗口多次缩放、最小化和恢复。 | 动态锁屏、静置、唤醒、解锁及后 90 秒重叠播放。完整组合仍未通过。 |
| 视频与恢复 | 前台 4K Main10 播放 22 秒，528 帧 x420。播放结束后采集未及时切到静置，记录过一次停帧事件，随后交互恢复。 | 该事件的显示画面与源帧没有精确配对。[验收方法](VALIDATION.md)说明判定边界。 |
| 构建 | [独立构建](REC-AI-GUIDE.md)匹配[原配套清单](../manifests/native-paired.json)中的 16/17 项和全部 55 项共享文件。FKI、Boot、恢复镜像与 Metal 匹配。OrangeFox 已完成全量构图。 | 未复现该旧包的 `kc.bin`。12 月 31 日的开发基线使用新编 KC，已独立启动。 |
| 网络 | [原生 Wi-Fi](REC-WIFI-NATIVE.md)在早期配套下能扫描并发起关联。 | 访客地址、路由和实际访问仍需按当前版本验证。 |

源码配套检查、可选的本地实物比对与通过条件见[三仓检查器说明](KERNEL.md#核对三个仓库)。正式交付使用[源码归档与恢复](SOURCE-RELEASE.md)。编译、实装比对、实机验收和公开发布分别记录。

## 查旧版本

当前仓库保留[组合负载基线](DEVICE-20261212.md)、[共享帧与完成回调](DEVICE-20261213-COMPLETION.md)以及[原始源码对照](SOURCE-MANIFEST.md)。早期实测与当时的启动方案绑定，旧安装命令不可直接用于原生桌面。

需要还原旧结论时，从包含历史的 Git 仓库按路径读取，不必切换开发分支。

```sh
git show 371ba5b2e24e:docs/REPRODUCIBLE-RESULTS.md
git show 371ba5b2e24e:docs/VALIDATION.md
git show 371ba5b2e24e:source/yudi-integration/docs/GPU-PLAN.md
git show be90c1b58316:docs/B13-DELIVERY.md
```

上述历史索引包含早期安装、菜单、网络、关机、内存和图形实验的配套提交与原始证据入口。已退出的工作流按对应提交查阅。以后只更新本页的当前结果，旧版本由 Git 保留。
