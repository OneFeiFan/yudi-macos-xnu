# host/vgpu_daemon

宿主侧的 Venus 渲染守护进程：在 Linux 用户态连接 fki 的 `/dev/xnu-hostcall`（misc 10:125），
把访客 XnuDrm 的命令转发给 virglrenderer 的 Venus 渲染器（WORKER_PROCESS 模式）。

- `vgpu_daemon.c` — 守护进程（GPL-2.0-only）
- `xnudrm_proto.h` — 宿主/访客共享的 hostcall 协议（GPL-2.0-only）
- `start_daemon2.sh` — 创建设备节点（`xnu-hostcall`、dma-heap 连续堆）并启动守护
- `daemon_supervisor.sh` — 崩溃自动重启
- `scan`/`gpu_stat.sh` — 运行状态检查
- `rebuild_daemon.sh` — 在容器内重新编译

设备节点约定：`/dev/xnu-hostcall`（主/次设备号 10:125，由启动脚本参数决定）。
dma-heap 节点：`qcom,display`(12)、`qcom,demura`(13)、`qcom,qseecom`(10)、`qcom,adsp`(5)、
`qcom,audio-ml`(14)、`qcom,user-contig`(6)、`qcom,system`(0/1)。

构建/运行说明见仓库 `docs/SETUP.md`。
