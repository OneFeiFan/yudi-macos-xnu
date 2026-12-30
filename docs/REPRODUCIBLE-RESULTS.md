# yudi 实测与复现索引

查当前入口用[组件状态](CURRENT.md)。本页只记录能改变使用或交付决定的结果。每个结论只适用于列出的版本和条件。

## 原生桌面 · 2026 年 12 月 30 日

主仓 `371ba5b2e24e` 记录[三仓配套](KERNEL.md)，渲染和启动修复见 `b0ff06389c29`。实机运行包 `kit-27517be01ebde929` 使用 OrangeFox、YudiGpu 与 TurnipMetal。后续本地构建工作与实机安装分开记录。

| 项目 | 已有证据 | 尚未证明 |
|---|---|---|
| 桌面与渲染 | [原生运行包](../tools/gpu-native/launch/README.md)进入桌面。Safari 150 持续 240.06 秒，页面 3083 帧，WebGL 1965 帧，报错 0。两窗口多次缩放、最小化和恢复。 | 动态锁屏、静置、唤醒、解锁及后 90 秒重叠播放。完整组合仍未通过。 |
| 视频与恢复 | 前台 4K Main10 播放 22 秒，528 帧 x420。播放结束后采集未及时切到静置，记录过一次停帧事件，随后交互恢复。 | 该事件的显示画面与源帧没有精确配对。[验收方法](VALIDATION.md)说明判定边界。 |
| 构建 | [独立构建记录](REC-AI-GUIDE.md)对应的本地对照中，[主清单](../manifests/native-components.json)有 15 项独立重建并匹配。FKI、Boot、恢复镜像与 Metal 分项匹配。 | `kc.bin` 与 `xnu.ko` 尚未独立重建。整包仍需旧归档中的共享输入，恢复镜像仍用固定构建配方。不能据此判定公开源码能从零生成整套成品。 |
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
