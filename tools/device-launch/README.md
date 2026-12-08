# 实机桌面启动链（2026-12-08 验收版本）

这里的脚本就是 2026-12-08 完成桌面验收时，平板上实际运行的启动链，
原样取自设备上的 `github-47723555518` 目录和 `xnu-native-e2e-test` 目录。
它们包含本机的绝对路径和针对当次构建的固定校验值，重新构建后需要按新
产物的哈希更新对应行。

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
