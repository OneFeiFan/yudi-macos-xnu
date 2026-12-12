# 已绑定的 yudi 桌面启动器

从 [GitHub Actions 安装包](../../docs/DEVICE-KIT.md) 运行 `prepare.py`，不要直接执行仓库中的模板。电脑端绑定器将工作盘路径、设备上的 inode、字节数、APFS 卷标识和组件摘要写入一个新的运行目录。每个发布目录对应一份独立工作盘。

| 文件 | 职责 |
| --- | --- |
| `start.sh` | 安装包生成的入口，核对组件摘要，设置本次工作盘和 Anland 包名。传 `--check` 时只校验 |
| `start-main.sh` | 由本目录的 `start.sh` 生成。加载配套模块，等待 Anland 的 Surface，启动采集、宿主与显示桥 |
| `boot-probe.sh` | 绑定后校验磁盘身份、KC 和模块。安装与桌面启动共用同一份磁盘 |
| `host-runtime.sh`、`bridge-runtime.sh` | 使用本版本的 `bin/`、`lib/` 和 `share/`，不依赖外部 chroot |
| `capture-startup-kernel.sh`、`watch-iosurface-import.sh`、`pool-watch.sh` | 将启动期证据写到工作盘同级的私有目录 `<disk>.yudi/visible-ab/`，保留首个异常 |
| `run-startup-worker.sh` | 保存被监控进程号、启动时间和退出状态 |

Android root 终端中，设 `release` 为刚暂存好的完整目录，再执行以下命令。常规启动使用默认会话名，按需也可传 `zero-diag-<唯一标签> observe`，标签用小写字母开头。

```sh
sh "$release/start.sh" --check
sh "$release/start.sh"
```

启动前先正常关闭上一份访客。不要对仍在运行的访客装载第二份模块。运行期间不自动切换 Magisk 默认配置。

## 验收

先确认可交互桌面，再核对会话的 `.bridge.log` 和 `.frames.csv`，`source=shared`、呈现计数增长且没有宿主上传。仅有启动器退出码 0 或首帧不足以判定通过。详见[分阶段验收记录](../../docs/CI-20261212.md)。

启动器不接管 Android 网络。访客的虚拟网卡由 XnuEthernet 配对到 xnu0，默认不配置路由、DNS 或共享上网。观察模式只记录异常，不从工作盘旁的日志目录执行命令，不自动卸载访客。早期 chroot、实验盘网络和停止助手仅供历史代码对照，不属于当前运行依赖。
