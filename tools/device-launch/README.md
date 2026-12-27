# 已绑定的 yudi 桌面启动器

从 [GitHub Actions 安装包](../../docs/DEVICE-KIT.md) 运行 `prepare.py`，不要直接执行仓库中的模板。电脑端绑定器将工作盘路径、设备上的 inode、字节数、APFS 卷标识和组件摘要写入一个新的运行目录。每个发布目录对应一份独立工作盘。

| 文件 | 职责 |
| --- | --- |
| `start.sh` | 安装包生成的入口，核对组件摘要，设置本次工作盘和 Anland 包名。传 `--check` 时只校验 |
| `start-main.sh` | 由本目录的 `start.sh` 生成。加载配套模块，普通模式等待 Anland 的 Surface，[独立启动实验](../../docs/DUAL-BOOT-STUDY.md#在橙狐内独立启动)只连接恢复环境已就绪的原生消费者。两者共用采集、宿主与显示桥 |
| `boot-probe.sh` | 绑定后校验磁盘身份、KC 和模块。安装与桌面启动共用同一份磁盘 |
| `fki-budget.sh` | [分段内存实验](../../docs/FKI-EXTENTS.md)共用的只读检查，核对预留与在线 CPU，按空闲页计算访客目标和宿主余量 |
| `host-runtime.sh`、`bridge-runtime.sh` | 使用本版本的 `bin/`、`lib/` 和 `share/`，不依赖外部 chroot |
| `capture-startup-kernel.sh`、`watch-iosurface-import.sh`、`pool-watch.sh` | 将启动期证据写到工作盘同级的私有目录 `<disk>.yudi/visible-ab/`，保留首个异常 |
| `run-startup-worker.sh` | 保存被监控进程号、启动时间和退出状态 |

恢复环境使用与启动器同时绑定的采集脚本。普通日志写满 64 MiB 后保留同一条内核消息流，只记本次会话的就绪及关机消息。完整 Android 仍沿用原来的采集时限。

Android root 终端中，设 `release` 为刚暂存好的完整目录，再执行以下命令。常规启动使用默认会话名，按需也可传 `zero-diag-<唯一标签> observe`，标签用小写字母开头。

```sh
sh "$release/start.sh" --check
sh "$release/start.sh"
```

启动前先正常关闭上一份访客。不要对仍在运行的访客装载第二份模块。运行期间不自动切换 Magisk 默认配置。

[橙狐一次性入口](../../docs/DUAL-BOOT-STUDY.md#橙狐一次性启动实验)使用重新绑定的分段 B13 实验包。`sh "$release/start.sh" --check host` 会额外核对工作盘、KC 和模块，输出 `FKI_BUDGET`、`YUDI_HOST_READY`、`YUDI_FOX_SESSION` 和 `YUDI_RELEASE_VERIFIED`。缺少会话名的旧包不可交接。只检查时不会启动工作进程。服务就绪、用户和 APK 检查由实验模块执行。

分段实验包可先运行 `sh "$release/start.sh" --check desktop`，只核对完整性、CPU 和预算，未启动访客。安装或恢复前把 `desktop` 换成 `install` 或 `restore`。只有 `--check` 时仍只检查文件完整性。普通包不提供额外预算检查。

## 验收

先确认可交互桌面，再核对会话的 `.bridge.log` 和 `.frames.csv`，`source=shared`、呈现计数增长且没有宿主上传。仅有启动器退出码 0 或首帧不足以判定通过。详见[分阶段验收记录](../../docs/CI-20261212.md)。

启动器不接管 Android 网络。访客的虚拟网卡由 XnuEthernet 配对到 xnu0，默认不配置路由、DNS 或共享上网。观察模式只记录异常，不从工作盘旁的日志目录执行命令，不自动卸载访客。早期 chroot、实验盘网络和停止助手仅供历史代码对照，不属于当前运行依赖。
