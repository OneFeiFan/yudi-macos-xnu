# yudi 面板直显

## 实机开发入口

2027-01-01 的 16 GiB 平板使用 26B123、`recovery_a 55739d3c`、`boot_a ca17d858` 和 13,184 MiB 独占池。直显包 `kit-b5bc29023502d636` 包含 XNU `c04d133c`、KC `13a37b71`、`xnu.ko 2ebf68d4` 和 `yudi-native-display e5d29ea8`。同槽的 `kit-a04be911459f16a0` 仍是共享单拷贝回退包。正常关机后才能切整包，不混用两版的模块、启动脚本和显示程序。工作盘与分区不随显示方案更换。

1. XnuDisplay 在 `yudi-panel-direct=1` 时借出原始 IOSurface 的页面。等待 GPU 写入完成，固定页并阻止后续 GPU 写任务覆盖。原有 `yudi-shared-copy-only=1` 保留固定布局约束。直显模式不写入差分暂存帧。
2. 宿主通过 `/dev/xnufb` 交接 DMA-BUF。显示程序将同一帧交给左右两个平面，由显示控制器将 1280×800 放大到 2880×1800。翻转完成后才释放前一帧。光标另用独立平面。
3. 显示程序直接接收本地输入。控制套接字用于接入和显式取样，不逐帧搬运。运行包去掉独立显示桥和放大用的 Vulkan 运行库。构建仍复用输入头和固定版本的 Anland 笔解码器。访客渲染仍使用 YudiGpu 与 TurnipMetal。

## 离线装配

从主仓执行。用当前源码的 [KC 构建入口](../../gpu-native/build/collection.py) 生成七驱动 KC 和校验回执，放到新目录 `$W/kc/{kc.bin,verify.json}`。配套的 `FKI_OUTPUT` 来自[精简宿主](../memory/exclusive/README.md)，`BASE` 指向上面已验证的回退包根目录，`ANLAND` 是有构建脚本指定提交的本地 Git 仓库。`W` 使用主仓 out 下独立路径。此增量入口复用未改组件，不替换首次装盘流程。

~~~sh
JOBS=12 bash tools/reproduce/host/display-modules.sh --exclusive "$FKI_OUTPUT" "$W/modules"
python3 -IB tools/boot-menu/panel/build.py "$ANLAND" "$W/display"
python3 -IB tools/boot-menu/panel/assemble.py "$BASE" "$W" "$W/runtime"
~~~

以新生成的 `active.conf` 和包内回执识别版本。启动须看到 `YUDI_PANEL_READY`、`YUDI_PANEL_KMS_ACTIVE`、连续翻转与上一帧释放。若缺失，保留该次日志和已验证整包，不自动切换显示路径。

## 组合验收 dp0101a

- 启动至采样结束 11,360 帧，序号连续，逐帧均为 `panel,0,0`，前一帧释放与帧号相符。访客发布日志 `copies=0`。零拷贝范围是合成后的主画面到面板，不含光标、视频解码、应用合成或诊断读回。
- Safari 负载 150 运行 240 秒，页面 3,385 帧、WebGL 2,104 帧，放大和缩小各 10 次，最小化和恢复各 9 次。两段 4K Main10 各 22 秒，各 528 帧 x420。锁屏后海浪动态转静止，按键唤醒并成功解锁。解锁后 90 秒页面 1,578 帧、WebGL 1,025 帧，第二段视频与 WebGL 重叠，两轮页面错误均为 0。
- 视频启动后第 3 到 21 秒的并发段，直显每秒 35.1 帧，呈现间隔中位数和 P95 为 25.1 与 50.1 ms。宿主 GPU 和显示进程占单核 4.24% 与 2.52%。旧包同段为每秒 32.4 帧，32.2 与 57.0 ms，GPU 和桥进程为 5.24% 与 1.99%。网页视口分别为 690×618 与 1033×586，进程分工也变了，仅作参考。
- 完整采样中宿主 GPU 与显示进程去重 DMA-BUF 常见 4.66 MiB，观测峰值 8.56 MiB，旧版并发段为 52.59 MiB。35 次文件描述符抽样不全，未按零计。共享池从 3.91 MiB 到峰值 7.81 MiB 后回到 3.91 MiB。宿主 GPU 进程 RSS 从峰值 700.6 MiB 降到 100.5 MiB。DMA-BUF 与 RSS 可能重叠，不累加。两类分配拒绝均为 0。
- 580 次采样 GPU 故障计数均为 0。环形缓冲覆盖了两颗 CPU 的部分早期明细。启动后第 1114 秒至结束，KGSL 提交与完成各 32,468 次，抢占与完成各 6,091 次。首次锁屏时 loginwindow 有 1 次准备超时，随后动画与输入恢复。等待重试 8,959 组均恢复，未放弃帧。
- 741 条 `YUDI_PANEL_CONFLICT` 表示版本号发生变化，其中 740 条记录在下一帧翻转完成之后，1 条早约 0.16 ms。版本号和日志时间无法证明实际改写时点。9 组放大前的帧抽样指纹均匹配。面板实际全屏、无明显接缝由用户确认。若再出现撕裂，先关联具体帧号、生产者写入时刻和显示完成时刻。完整组合采集可以使用 `YUDI_GPU_DIAG_TRACE_KB=12288` 减少早期明细覆盖。
