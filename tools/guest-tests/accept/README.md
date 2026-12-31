# 本机回环组合验收

独立的压力页回执、窗口操作和 AVFoundation 播放器，仅供 [实机验收](../../../docs/DEVICE-20261212.md)。不随启动包分发。历史归档中的播放器使用单独的签名。此目录下是后续可重建的观测播放器源码。重新编译的程序需另行确认签名和摘要，不能直接套用留档标识。

- 在 macOS 上用 `bash build-player.sh NEW_DIR` 单独构建 arm64 观测播放器。监测器的像素格式自检不能代替播放。
- 准备已核验的 12 月 12 日三项素材。当前脚本只接受当时的实拍片段与 688268e 的完整签名播放器。该批次的无签名资源副本无法通过严格验签。网页取自 [stress.html](../safari/stress.html)。既有客体文件放在 `/private/var/tmp/ASSETS`，保留原目录和证据。
- 实机确认已加载受测版本，先按首故障流程启动联合采集，核对探针、访客回执、源帧和面板。再从此目录执行 `python3 -IB stage.py RUN /private/var/tmp/ASSETS PLAYER_DIR > JOB`，PLAYER_DIR 包含 YudiPlayback.app，脚本逐一校验可执行文件、Info.plist 和签名资源后打包。将输出交给本轮 REC 控制台的 `collect-gpu-guest-incident.sh console-send RUN`。脚本在访客创建全新的 `/private/var/tmp/yudi-accept-RUN`，检查签名、摘要，在 127.0.0.1 上启动回执服务。仅当收到 YUDI_COMBO_ASSETS_READY 才能继续。
- 在新目录内通过 `sh session.sh ACTION` 逐项操作。先 browser，再 windows。首段 240 秒内反复执行 enlarge、resize、minimize、restore，核对窗口 ID、实际边界及最小化状态。用 metrics 读取页面帧数、WebGL、可见性和错误计数。video-before 启动第一段播放，再用 progress-before 查看 22 秒时间线和 x420 输出。保留完整 server.log 及 before/playback.log。
- 单独验证锁屏动画、静置、唤醒、正常解锁。使用 browser-post 在原窗口启动 90 秒页面，WebGL 运行期间用 video-after 和 progress-after 覆盖第二次播放。比对两段实际帧、重叠区间、资源峰值及回收和全程交互。旧采集记录只作对照。
- 严重故障时立即锁存首故障并执行 stop，停止页面和本轮播放器。采集失效或目标错误也要停载，单独记录证据缺口。常规超时按告警记录。服务绑定回环地址，限时 35 分钟，close 仅面向本次标识的单标签测试窗口。所有操作由外部按阶段调度，脚本不会自动操作锁屏或输入登录信息。

## REC 实机补充

- 让采集器和 stage.py 共用新的 RUN。SESSION 取自活跃的 .recovery-result，由 boot_id 和控制器 PID 组成，不带 zero-diag-recovery- 前缀。SHA 使用 active.conf 上的完整 launcher_sha256。确认启动版本和联合采集都已就绪。
- 电脑端运行 `python3 -IB record-rec.py SERIAL SESSION SHA RUN NEW_LOG`，指定本地私有新文件。它用只读 ADB 连接，先核对设备启动、工作盘、固件路径、运行包和采集目录。看到匹配的 BOUND 后再操作。流中记入分阶段资源、帧和筛选过的内核输出。FINISHED 代表采集器已结束。incident_seen=1 或 interrupted 时查首故障，缺失的时间段不能作为通过凭证。该脚本不会停载，也无法保证内核 panic 时最后几行已送达。
- 在橙狐中通过 `sh watch-rec.sh SESSION SHA RUN` 将额外采样输出重定向至独立私有文件。仅用于本次已准备好的测试目录。每秒记录 uptime、阶段、三个进程的 CPU 时钟和常驻页、宿主可用 KiB、按 inode 去重的 DMA 缓冲字节数和数量。发现首故障或采集结束时，在同一启动的控制台锁内请求 session.sh stop。STOP_REQUESTED 只表示已发送，仍需核对页面和播放器是否停下。绑定失效或控制台有未完成的程序时不能继续。采集和监视在开始负载前都需确认就绪。
- AppleEvents 返回 -1743 时，保留当前权限。可用 open240 或 open90 通过系统 open 打开同参数的 Safari 页面，通过正常输入设备操作测试窗口。geometry 只读取前台进程和可见 Safari 窗口 ID、位置与大小，不读取网页内容。结合页面 visibility 和计数核实缩放、最小化、恢复及有效负载。仍需验证多窗口和第二次播放重叠。

## 受限串口

仅接受桌面查询和关机的访客保留原串口白名单。宿主对 `arm-gpu-diagnostics.sh` 和 `watch-rec.sh` 同时导出 `YUDI_GPU_DIAG_MANUAL=1`。保持原有的会话绑定、采集时限和首故障判定。若橙狐已经退出，两个资源采集工具还会校验本次启动的内存释放、ADB 恢复记录，以及显示进程的可执行文件和日志归属。此模式不会向串口发送脚本，也不会在故障后通过串口查询历史记录。

1. 预先用同一版 `sh forward-gpu-guest-log.sh guest-script RUN SECONDS` 生成一次性脚本，交给当前登录账户。核对与启动器输出的 SHA-256 一致。收到 `GPU_DIAGNOSTICS_WAIT_GUEST` 后，在访客终端执行 `sh ./guest.sh RUN SECONDS </dev/null >/dev/null 2>relay.err &`。要求登录用户有权写入 /dev/console，且可以读取所需的事件流。脚本退出时会移除自身。
2. 宿主仍须等到真实的时钟锚点、事件流回执和 `GPU_DIAGNOSTICS_READY`，再核对探针、像素和采样。手动模式的监视器只报告 `GUEST_STOP_REQUIRED`，必须另备随采集终止或失联而停载的访客看护，并确认停载生效。
3. 在登录账户下运行已校验的测试页面和观测播放器。最小化时短暂标记静置，恢复后立即标记活动。重叠播放要从前台启动播放器，确认窗口可见、播放日志的 `visible=1` 和后台 WebGL 计数同时增长。仅在访客回环地址提供网页。使用重编播放器时另记摘要、严格验签和真实解码结果。出现故障时留存同轮访客日志，按需在终端读取历史。完成时用 `logger -t yudi-gpu YUDI_GPU_RELAY_PROBE_RUN.DONE` 结束转发，替换其中的 RUN。
