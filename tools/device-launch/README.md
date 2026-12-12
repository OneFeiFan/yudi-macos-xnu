# 实机桌面启动链

新安装使用 [Actions 安装包](../../docs/DEVICE-KIT.md)中的 `prepare.py`。它调用
`bind-candidate.py` 将工作盘路径、设备上的 inode、字节数、卷 UUID 和配套组件摘要绑定到新目录。
`boot-probe.sh` 是模板，直接执行会拒绝启动。以下保留早期验收背景。

## 文件与设备位置

| 文件 | 设备位置 |
| --- | --- |
| `start.sh`、`host.sh`、`bridge.sh`、`run-startup-worker.sh`、`watch-iosurface-import.sh`、`capture-startup-kernel.sh`、`boot-probe.sh` | `/data/local/tmp/yudi-redeploy-20261207/github-47723555518/` |
| `enter-desktop-ns.sh`、`pool-watch.sh`、`stop-iosurface-import.sh` | `/data/local/tmp/xnu-native-e2e-test/`（`pool-watch.sh` 在 `unified-dma16/` 子目录，`stop-iosurface-import.sh` 在 `visible-ab/` 子目录） |
| `start-network.sh` | 与 `start.sh` 同目录 |

## 入口

```sh
su -c 'cd /data/local/tmp/yudi-redeploy-20261207/github-47723555518 &&
        YUDI_RECOVERED_NETWORK=0 sh start.sh zero-diag-<tag> observe'
```

`start.sh` 依次完成：consumer 应用就绪检查、ftrace 采集、kernel/watch 采集进程、
`boot-probe.sh desktop`（加载 xnu.ko）、host 守护进程、显示桥；最后写出
`visible-ab/<tag>.launcher.status` 并打印 `launcher_ready`。验收看
`<tag>.bridge.log` 的 `source=shared` 与 `presented`，以及 `<tag>.frames.csv`。

## 脚本里的固定校验值（当次验收构建）

- `start.sh`：`libvirglrenderer.so.1` = `b6b2f16f...`，`vgpu-daemon-m2v-fence` = `f0c3d869...`
- `boot-probe.sh`：`xnu.ko` = `e42c81eb...`、`kc.bin` = `2d5815ae...`、
  `trustcache.bin` = `4509f1a6...`，工作盘 inode/大小 = `923406,50000000000`
- `host.sh`：chroot 内 `libvirglrenderer.so.1` 同一校验

重新构建宿主组件或访客组件后，这些值必须替换为新产物的 SHA-256；否则
`start.sh` 会在前置检查阶段以 `STARTUP_FAILED` 退出。

## 依赖

- chroot（`/data/local/chroots/debian-arm64/rootfs`）内的
  `tmp/yudi-github-20261207/` 需要放入 `host-display` Action 产出的
  `libvirglrenderer.so.1`、`vgpu-daemon-m2v-fence`、`display-bridge` 和
  `libdisplay_producer.so`。
- `yudi_dma16.ko`、`yudi_scanout.ko`、`xnu.ko` 需要先由重启后的加载脚本 insmod。
- Anland 消费端（`com.anland.consumer.yudisafefence`）和 display daemon
  socket `/data/local/tmp/display_daemon.sock` 必须可用。
