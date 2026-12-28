# 橙狐独立桌面合装与内存回收

2026 年 12 月 28 日 · yudi 16 GB · A 槽 · macOS 27.2 · B13

本机使用 `e7f4e3b6`。实机已进桌面，访客读回 8 核、8 GiB，观察越过此前两次宿主自动复位的时间点。**不要选择“恢复上一启动项”。** 开发机的直接上一项是启动检查失败的中间包。跨镜像恢复要按[恢复顺序](#恢复顺序)操作。

| 配套 | SHA-256 前缀 | 范围 |
| --- | --- | --- |
| Boot | `691f9d17` | 复用已安装的 5.10.272，A 槽未改动 |
| 橙狐 recovery | `2150dc81` | 在 4422 项 CPIO 内仅替换触控与显示、首取控制器、文件助手 ZIP 和启动脚本 |
| 输入与文件 | `7e3a5d7c` · `2512ec1f` · `789ef796` | [唤醒首笔](REC-INPUT-DAY.md)、[Finder 文件助手](REC-FILE-WORKDAY.md) |
| 访客 KC | `e062e4ff` | 无线初始化与供电配套，保留原工作盘身份 |
| 启动器与运行归档 | `e7f4e3b6` · `a7cb3576` | 带启动预算和独立会话内存回收，保留 B13 共享单拷贝 |

## 故障和修正

- `ca5ff38e` 启动后，Linux 的 xnu-cpu 申请普通页时触发全局 OOM。内核找不到可终止的进程，随后看门狗执行复位。早期 `b547db48` 没有复位末端记录，不能归为同因。
- `ecafab15` 已把启动前的宿主余量设为至少 4096 MiB，并单留 256 MiB 余量。根据 MemFree、空闲 CMA 和引导所占的整段容量计算，目标按 256 MiB 取整，上限 9216 MiB。本次 FKI 实收 8192 MiB。这个预算只约束交接时刻。进入桌面后约在访客启动第 65 秒，KGSL 分配 4 KiB 子页时再次触发宿主 OOM。申请栈不能确定整个缓冲的大小。
- 宿主没有交换空间。核对 FKI 使用的 `mm/vmscan.c`，`prepare_workingset_protection` 按全机管理的页数计算文件缓存下限。`clean_min_ratio=15` 时下限为 2,382,176 KiB。第二次故障首次 OOM 的干净文件页为 2,382,008 KiB，低 42 页。在该配置下，低于下限且无法回收匿名页时，内核会跳过文件页和 slab 的回收。
- `51197fc4` 在实机 Shell 逐字节读取 sysctl 时提前遇到 EOF，启动检测已拦截，访客未加载。该包仅留作失败记录。
- `e7f4e3b6` 复用现有 REC 会话的内核日志读取进程，启动确认前用 `cat` 完整读取 sysctl。仅在已解密 yudi 橙狐、独立显示套接字存在、无交换空间、工作集保护开启、匿名页下限 15%、文件页低水位 0% 时处理已知的 15% 或 0% 配置。将 15% 临时改成 0%，回读失败或配置未知则拒绝启动。正常退出或收到终止信号时，若仍为本次设置值则恢复原值。不会持久化修改 Android。进程被强杀可能来不及恢复，回到橙狐应核对原值。

## 装配

沿用[已校验的本机组件包](REC-REBUILD.md)，需要原有工作盘绑定信息和可再生成的外部工具。其余源码只从主仓读取。以 Linux x86_64 为例，设好以下变量，使用全新输出目录。

| 变量 | 要求 |
| --- | --- |
| `CACHE`、`INDEX_SHA` | 本机私有组件目录与已保存的索引摘要，切勿上传 |
| `YUDI_JOINT_FOX` | 橙狐源树绝对路径。需要 AOSP `external/avb` 的 `5ac0c3a071d811846a62412383dd6e259f341e6e` 和 `system/tools/mkbootimg` 的 `808ecd09666ffe0ff5800f02af693abce56eb395`，含公开测试密钥。仅限这套开发固件 |
| `YUDI_JOINT_OBJECTS` | 匹配的橙狐输出根目录，提供 `host/linux-x86/bin/lz4` 及 `target/product/yudi/build_fingerprint.txt`。工具和指纹由 [image.py](../tools/boot-menu/joint-day/image.py) 校验 |
| `YUDI_FILES_SSL_DEV` | `libssl-dev_3.0.13-0ubuntu3.18_arm64.deb` 的绝对路径，按[固定清单](../tools/boot-menu/wifi/ubuntu-arm64.sha256)校验 |

```sh
umask 077
export PATH="/usr/sbin:/usr/bin:/bin:$PATH"
export YUDI_JOINT_FOX YUDI_JOINT_OBJECTS YUDI_FILES_SSL_DEV
mkdir -p out
python3 -IB tools/boot-menu/joint-day/build.py \
  --cache "$CACHE" --sha256 "$INDEX_SHA" --output out/session
cat out/session/build.json
```

默认在封包前合并两项内存修正。输出 `image/`、`installer/` 和 `prepared/`。`deployed=false` 表示装配工具不操作设备。按 `build.json` 核对配套版本并保留生成的清单。历史比较参数 `--offline-baseline` 和 `--offline-guard-only` 会复现故障版本，禁止上机。组件包、配对的工作盘与橙狐构建产物由使用者提供。干净源码加上述输入重新装配，5 个传输文件、295 个安装器文件和 15 个镜像配套文件与原包逐项相同。未验证空白设备首次安装。

## 安装和验证

只适用于已有匹配原盘、工作盘和 [b547db48 配套](REC-COMPLETE.md) 的开发设备。先停机并保留完整恢复分区、原选择记录和上一套运行目录。严禁将本设备的路径、槽位或整包复制到另一台平板。

1. 核对本机 Boot、槽位、分区大小、工作盘路径与文件身份。用 `prepared/recovery.sh check` 核对传输，再以匹配安装器的 `stage-kit.sh` 准备新运行目录。不能在宿主已启动访客时切换。
2. 若已是 `2150dc81`，跳过镜像写入。旧版 A 槽仅在目标与 [recovery-a.sh](../tools/boot-menu/joint-day/recovery-a.sh) 的各项限制完全匹配时支持 `backup` 和 `install-e7f4e3b6`。这段维护脚本锁定实验机分区、备份目录和完整摘要。保留独立的电脑端备份。
3. 在新橙狐解密后，以 `sh recovery.sh select` 选择已准备的版本。核实 `active.conf` 和对应的 `before.conf`。使用菜单的“macOS · 独立启动”。不需要格式化、下载镜像或重复刷 Boot。
4. 用 [watch.sh](../tools/boot-menu/joint-day/watch.sh) 在启动时实时读取，保留私有日志。断线后先核对启动 ID，不能把旧的 `presented` 当作当前会话。

```sh
adb -s "$SERIAL" shell sh -s < tools/boot-menu/joint-day/watch.sh > "$PRIVATE/session.log"
python3 -IB tools/boot-menu/joint-day/report.py "$PRIVATE/session.log"
```

## 实机观察

同一次运行，FKI 分配 8 GiB、CPU 从 0 开始使用 8 核。macOS 确认 8,589,934,592 字节和 8 个逻辑 CPU，WindowServer、Dock 与 Finder 均存在。显示桥报告 `source=shared`，`host_uploads=0`，新帧经 GPU 复制。空闲重复扫描不计新帧。

连续 210 组样本覆盖 236.52 秒。KGSL 全机页分配峰值约 1.90 GiB，结束时约 704 MiB。文件页回收计数增加 785,185，按 4 KiB 页累计约 3.00 GiB，可能含同一页的多次回收。呈现后干净文件缓存最低估算 1,639,396 KiB，此估算不含隔离页。宿主空闲最低采样 181,460 KiB。超过 5 分钟时仍在原会话，OOM 终止计数为 0。退出恢复已做 Shell 模拟和橙狐独立读写验证，实际运行的桌面未为验证而关机。

本轮只验收启动、内存回收和上屏。双热点切换、首笔、文件收发未在这次会话逐项重测。没有新的 GPU 压力测试、长时日用结论或 8 GB、12 GB 机型实测。

## 恢复顺序

桌面运行时不要切换。先正常退出访客，确认模块和工作盘已释放，再回 Android。保留 `recovery_a` 与选择历史。按已配套的 `select-kit.sh restore` 和当前启动器完整摘要逐级恢复选择，每步核实保存的前项，不在中间版本启动访客。正常新装从 `e7f4e3b6` 回 `b547db48`。本开发机保留了 `e7f4e3b6 → 51197fc4 → b547db48` 的两级记录，第二步同样必须执行。到达 `b547db48` 后用配套的 `restore-5ac36f4c` 恢复并全量回读原橙狐，配对一致才可独立启动。不要回到 `710b9aac`、`ca5ff38e` 或 `ecafab15`。任何一项不匹配都应保留现场。
