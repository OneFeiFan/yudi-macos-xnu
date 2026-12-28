# 橙狐独立桌面更新 6e4ab088

2026 年 12 月 28 日 · 小米平板 6 Max · A 槽 · 16 GB 开发机

**已从橙狐进入桌面，原生 Wi-Fi 接口未就绪。** 在橙狐中选择“macOS · 独立启动”。本次保留原 Boot、访客 KC、GPU 库、工作盘、8 核配置及内存回收策略。无需重下系统盘。

本机从 [e7f4e3b6](REC-JOINT-DAY.md) 正常退出后，已[隔离已知失败的上一项](REC-JOINT-RESCUE.md)。A 槽橙狐写入并回读一致。重启后菜单、选择器、输入程序、首取控制器、文件助手分发包和启动脚本均与构建结果一致。当前选择为 `6e4ab088`，前项为 `e7f4e3b6`。Boot 配套、工作盘复用及内存预算通过预检。首次实机已进入桌面。访客报告 8 个逻辑 CPU、5.75 GiB 内存。宿主扫描到 7 项，访客列出 en2 但没有可用的 BSD 接口。详见[无线接口首次注册](REC-WIFI-BSD.md)。

**如需退回，必须成对恢复橙狐和运行包。** 见[更新与恢复步骤](#从-e7f4e3b6-更新与恢复)。

| 用户操作 | 变化 | 证据 |
| --- | --- | --- |
| 在橙狐查看或确认恢复目标 | 菜单和选择器拒绝四个已知失败版本及失效的旧确认，保留选取文档入口 | 增量链接 ARM64 菜单，编译完整头文件，隔离演练现役与候选互换 |
| 从 Finder 发送文件 | 回执不完整会提示先查平板副本，避免重发，首取控制器与新版 ZIP 配套 | [真实控制器和丢包回放](REC-TRANSFER-CONTINUITY.md) |
| 手写过程中设备断开又以同名节点出现 | 结束旧笔触，忽略残留事件，重新接收新笔第一划 | [两种笔的 HID 回放](REC-INPUT-RESUME.md) |
| 评估启动内存 | 维护工具校验本版预算和启动器身份，拒收其他版本的报告 | [只读预检](REC-RAM-PROFILE.md)，尚未接入菜单 |

## 构建

从主仓根目录使用 WSL 或 Linux。准备[合装的固定工具和私有组件](REC-JOINT-DAY.md)、[原橙狐对象和菜单投影](REC-SESSION-SAFE.md)以及[输入构建环境](REC-INPUT-RESUME.md)。`CACHE` 是本机的组件目录，`INDEX_SHA` 是保存时记录的索引摘要。输出目录必须全新。工具不会连接设备。

~~~sh
umask 077
export PATH="/usr/sbin:/usr/bin:/bin:$PATH"
base=out/rec-home-1228
src=tools/boot-menu/joint-day
mkdir -p "$base/tmp"
python3 -IB "$src/home/menu.py" "$base/fox"
python3 -IB "$src/build.py" --cache "$CACHE" --sha256 "$INDEX_SHA" \
  --home-menu "$base/fox" --output "$base/candidate"
(cd "$base/candidate/service" && sha256sum --strict -c SHA256SUMS)
~~~

装配入口会为依赖的英文工具输出固定命令语言，中文系统可以沿用原有桌面语言。第一步只重编受影响的 OrangeFox 文件，使用已有对象和独立目录，最多三路并行。第二步从原始组件还原安装器、编译新输入程序和文件首取控制器、更新双热点菜单的对应摘要，合装 recovery 与运行包。入口会拒绝混用历史实验参数或旧输入件。保留旧装配入口以复现原版本。当前安装器仍需本机配套和固定的私有输入，公开源码本身不含系统盘、个人文件或设备备份。

| 配套文件 | SHA-256 前缀 |
| --- | --- |
| `image/recovery.img` | `01e9da6a` |
| `prepared/kit-6e4ab0884be5dd9f.tar.gz` | `9e41ffb0` |
| `start.sh` | `6e4ab088` |
| 菜单、选择器 | `bb6ec435`、`13a22fa8` |
| 输入程序、首取控制器、助手 | `481b4b63`、`a7b5ba92`、`5bae5974` |

`build.json` 保存完整摘要与配套结论。对比上一版 `e7f4e3b6` 的 82 个归档文件，变化限于 `start.sh`、`REC-INPUT.json`、`REC-INPUT.sha256` 与 `sha256.installed`。双热点、首取和文件选择预检不代表真实无线已切换。新助手只用于这份配套，已保存旧助手的用户还需通过首取流程重新取得新版，并核对版本。

## 离线验收

~~~sh
python3 -IB tests/test_rec_joint_home.py -v
python3 -IB tests/test_rec_joint_home_live.py "$base/candidate"
python3 -IB tests/test_rec_joint_home_service.py "$base/candidate"
~~~

第一项不需要设备。后两项还需 bubblewrap、旧合装 `out/rec-joint-day-1228/session` 和匹配 Boot。隔离环境用普通文件表示分区，模拟设备属性。升级检查会实际运行两版安装和选择脚本的预检，覆盖拒绝错配、切换、双热点预检和退回原选择，工作盘夹具不变。分区脚本演练用模拟启动预检和同步操作，检查低电量、历史未隔离和已有请求时拒绝写入，并模拟首次写入中断后恢复。演练无法证明断电时真实闪存的持久性。

## 从 e7f4e3b6 更新与恢复

这是一台已绑定工作盘的开发机专用过渡。目录和槽位不匹配就停止。菜单、安装器和运行包要一起更新，不能只换 ZIP 或单独刷分区。

1. 正常退出访客并确认模块和工作盘释放、橙狐可交互、回收参数已恢复。保留当前和原始两套镜像、选择历史及运行目录。按[恢复说明](REC-JOINT-RESCUE.md)先隔离本机的 `51197fc4` 记录，保留 `e7f4e3b6` 为当前选择。日常升级不执行 `prepare-b547`。
2. 核对 `service/SHA256SUMS` 和 `build.json`，在旧橙狐已解密时以 `prepared/recovery.sh check`、`stage` 预置新包。此时不要选择新版本。仅限本机、已核实同一 Boot 与 A 槽时，维护脚本使用设备侧 `/data/local/tmp/.yudi-home-6e4ab088` 下的 `recovery.img` 和独立 `rollback/`，目录须由 root 独占。
3. 先用本次 `service/recovery-a.sh backup` 保留本机 `2150dc81` 并另存到电脑，确认两份完整摘要匹配后才可用 `install-6e4ab088`。回读不一致时保留当前维护会话并核对恢复结果。重新进入对应橙狐并解密后，才用 `prepared/recovery.sh select`。核实当前选择、保存的前项及 `service/ram.sh` 回执。
4. 若需退回，在访客停机且 Android 已启动时，用本次 `prepared/select-kit.sh restore` 和完整候选启动器摘要恢复原选择。核对 `active.conf` 已指向 `e7f4e3b6` 后，用本次维护脚本 `restore-2150dc81` 回写并读回匹配的旧橙狐。两者一致才可启动原桌面。旧版 `restore-5ac36f4c` 属于更早的版本，不能混用。

后续实机验收还需确认触控位置、真实文件收发、换笔后的第一划、无线重连及正常退出。保留 [12 GB 预算候选](REC-COMPACT.md)和 [GPU 预分配实验](REC-HEADROOM.md)在独立路径，两者都未加入本包。8 GB 仍无足够证据支持独立启动。本版尚未做实机压力或长期稳定性验收。
