# 原生桌面实机验收

查已完成的范围见[实测索引](REPRODUCIBLE-RESULTS.md)。设备入口和恢复条件按[原生启动说明](../tools/gpu-native/launch/README.md)执行。先核对实际加载的版本、工作盘和会话。保持现有恢复点，确保只有一人协调设备。

## 运行一轮组合负载

1. 先做受影响的定点检查。冷启动留存早期轨迹和池快照。按[组合验收工具](../tools/guest-tests/accept/README.md)开启首故障采集，确认时间锚点、事件流、专用探针、共享源像素和屏幕像素都出样。
2. 运行 [Safari 压力页](../tools/guest-tests/safari/stress.html)，负载 150，种子 20261202，持续 240 秒。多个窗口反复缩放、最小化、恢复。记录页面帧数、WebGL 回执、窗口变化和交互恢复。
3. 前台播放真实 4K Main10 视频 22 秒。核对播放器 PID、x420 实际帧、共享源和面板变化。遮挡播放的解码帧只能证明解码。执行动态锁屏、静置、唤醒、解锁，再跑 90 秒 Safari，同时重叠第二次播放。
4. 需要持续更新时标记 `active`。正常静止或锁屏停止动画后及时标记 `idle`。普通锁屏准备、Core Animation、围栏、SkyLight 或解码超时单记时间、阶段、进程、次数、前后帧和恢复情况，继续负载。
5. 首个严重故障立即锁存并停载。包括持续无响应、黑屏花屏、实际分配失败、进程退出、GPU 挂起、恢复失败、画面损坏或共享单拷贝失效。保留现场，采集完成再恢复。采集失效或负载无效也须停止并记录缺口。

## 判读与公开结果

每轮渲染改动仍须完整组合验收。比较同条件下的有效新帧、实际共享单拷贝、CPU、帧间隔、内存峰值和回收、分配失败与 GPU 异常。分开统计静置和活动时段。只有源帧没有面板证据时不能声称已上屏。普通告警和首个严重故障分列。相同构建沿用有效结果，缺证据时先补缺口，修复后的新构建完整复验。原始设备日志和私有材料留在本地。

## 准备公开实拍素材

从 NASA 下载 `ISS_Crew_Earth_Observations_2160p.mp4`。从 00:12 取 22 秒，保留 3840×2160，转成 24 fps、HEVC Main 10。播放验证使用相同片段并记录解码输出尺寸、x420 平面、递增 PTS 和进程自然退出。 [NASA 下载页](https://svs.gsfc.nasa.gov/30771/)

```sh
ffmpeg -ss 12 -i ISS_Crew_Earth_Observations_2160p.mp4 -t 22 -an \
  -vf 'fps=24,format=yuv420p10le' -c:v libx265 -preset ultrafast -crf 24 \
  -x265-params 'pools=12:log-level=error' -tag:v hvc1 -movflags +faststart \
  nasa-iss-earth-main10.mp4
ffprobe -v error -select_streams v:0 \
  -show_entries stream=codec_name,profile,width,height,pix_fmt,avg_frame_rate,duration \
  -of default=nw=1 nasa-iss-earth-main10.mp4
```

如需看编解码条件是否一致，用 `ffprobe` 核对格式。视频文件摘要只在使用相同编解码器版本和设置时用于逐字节比较。
