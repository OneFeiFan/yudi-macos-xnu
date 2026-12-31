# 橙狐独立桌面用满八个核心

本页保留早期容量对照，当前配置见[独占内存实测](../tools/boot-menu/memory/exclusive/README.md)。

**四核与八核均已实机进入桌面，内存均为 7936 MiB。** 两个基线版本共用同一套 Android 内核、橙狐镜像和 macOS 内核。这里的“用满”指 8 个访客执行线程都能被调度，Linux 仍负责设备中断、输入、显示和存储。不要把宿主线程赶出所有 CPU，也不要按标称容量给访客预分配全部内存。

| 独立模式 | 访客 vCPU | 访客内存 | 证据 |
| --- | --- | --- | --- |
| 四核配套 `a7d81682` | 4 个，分别在 4–7 | 实收 7936 MiB | 实机从橙狐进入桌面。16 段，访客读回 8321499136 字节。 |
| 八核配套 `648afaff` | 8 个，分别在 0–7 | 目标 9984 MiB，实收 7936 MiB | 与上一行相比，77 个文件内容、模式和属主不变。启动脚本、校验清单和新增的一次性内存工具共 5 项变化。已进入桌面并响应点击。 |

后续两次[分配对照](REC-ALLOC-READBACK.md#实机对照)只换宿主 XNU 模块与配套校验。目标 8960 MiB，实收仍为 7936 MiB，8 个核心均有进展。

两份基线的 KC `65cd6ba2`、XNU 模块 `16f98f36`、渲染库 `26dfee96`、恢复镜像 `917d5ad6` 均沿用四核版。新增的无线队列研究件不在包中。本表短号只用于辨认本地记录。每台设备的工作盘标识不同，实际交付时以本机生成的完整摘要为准。

## 2026-12-28 实机结果

16 GB 平板上，四核会话正常关机并返回橙狐。核实进程与三个模块退出后切换到八核，沿用同一次 Linux 启动。通过橙狐的“macOS · 独立启动”进入桌面。下表的内存单位为 MiB，方案同时启用了两项选项，不能据此判断单项性能收益。

| 证据 | 四核 | 八核 |
| --- | ---: | ---: |
| 处理器绑定 | 4–7 | 0–7 |
| 采样期间有执行增量的访客线程 | 4 / 4 | 8 / 8 |
| 分配目标 → 实收 | 7936 → 7936 | 9984 → 7936 |
| 分配段数 | 16 | 16 |

- 回读 `hw.ncpu=8`、`hw.memsize=8321499136`。XNU 启动核 0、辅助核 1–7 均注册。2.16 秒内有 IRQ 和各线程执行进展。Linux 与访客共享处理器，`schedstats=0`。八核采样在桌面启动期，四核为稳定桌面，不能直接比较 CPU 压力、帧率或能耗。
- 在触屏输入设备注入一次“关于本机”点击，显示缓冲画面从“通用”切到“关于本机”，内存显示 7.75 GB。对应采样中 `presented` 从 137 增至 146，`source=shared`、`host_uploads=0`。这是桌面交互检查，未做人手触控、长稳和整套渲染验收。[八核退出](REC-CPU-EXIT.md#八核实机退出)后续单独完成。
- 四核退出时，单独对闲置工作盘建议释放文件缓存，驻留量从 3612464 KiB 降至 0，系统空闲量从 8875988 增至 12500720 KiB。文件标识、长度、已分配块数和修改时间未变。八核启动时，渲染库调试页又从 228528 KiB 降至 0。这两次回收发生在不同阶段。运行中再次缓存工作盘属于正常读写。
- 实际预算盘点时空闲 12605228 KiB，宿主保护线 1984 MiB。启动器传入 9920 MiB，加上 94846976 字节引导区后向下对齐到 9984 MiB。FKI 的 `owned`、`span` 和访客读数均为 7936 MiB。原分配器只会从 512 MiB 依次降档，16 段的组合只能是 15 × 512 加 1 × 256 MiB，已接收范围内没有空洞。分配完成后宿主仍有 4396912 KiB 空闲，这个读数不能排除申请期间曾短暂跌破保护线。
- [诊断构建](REC-ALLOC-END.md)复现了同一结果的不同成因。`648afaff` 没有记录分配终止原因。保留保护线和引导区边界，不能据此认定设备固定只能分给访客 8 GiB。
- 访客 Data 卷剩 2211676 KiB。已知低空间告警与分配器的 RAM 差额分别处理，见[卷空间检查](REC-GUEST-SPACE.md)。没有删除工作盘内的文件。

## 构建选项

沿用[联合装配](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-SWITCH-DELIVERY.md#装配)的配对输入和安装器。请从同一份候选源码生成安装器。已核对的同一套恢复镜像可复用。将 `B` 设为新的输出目录，`IMAGE` 指向对应的镜像目录。使用已有备份和测试盘，不需要再下载系统。

~~~bash
mkdir -p "$B"
CACHE="$INSTALLER/rec-memory"
if [ ! -d "$CACHE" ]; then
  CACHE="$B/cache"
  bash "$INSTALLER/rec/tools/boot-menu/memory/build.sh" "$CACHE"
fi
python3 -IB "$INSTALLER/prepare.py" --rec-tune --rec-all-cpus --rec-cache "$CACHE" \
  --rec-state "$STATE" --firmware "$FIRMWARE" --output "$B/prepared" \
  --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$IMAGE" "$PEN" "$SCAN" \
  --rec-wlan "$ROUTE_KC" --rec-files --rec-power "$POWER" --rec-switch "$SWITCH" \
  --rec-desktop-wifi "$NETWORK" "$CLIENT"
python3 -IB "$INSTALLER/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$B/prepared"
~~~

本版 Actions 配置为 `fki-loans-v1` 配套提供 `rec-memory` 目录。源码离线打包可用 `YUDI_REC_CACHE_BUILD=1` 开启预编译。无预编译件时，上例只需本机交叉编译内存工具，依赖 AArch64 GNU 工具链及静态 libc。其他渲染库版本请省略 `--rec-cache`，以免混用不匹配的调试段范围。

两个选项互相独立，都要求 `--rec-tune`，都默认关闭。

- `--rec-all-cpus` 仅在独立桌面选择 `cpus=8 cpu_first=0 park_secondaries=0`。安装和恢复仍用 `cpus=4 cpu_first=4`。若宿主在线核心不足，保留原有预检拒绝。CPU 0 是小核且承担中断，CPU 7 还要运行监控线程。见[核数及中断边界](REC-CPU-CORE.md)。
- `--rec-cache` 只对经验证的这一版渲染库，在取得启动锁后向 Linux 建议回收不参与运行的完整调试文件页。使用本地已知来源的构建目录。六阶段采样失败不改变预算。没有常驻服务，不清空全局缓存，不写工作盘。见[分项与回收边界](REC-MEMORY-ACCOUNT.md)。

实机四核版在预算生效时距下一个 8192 MiB 目标还差 54616 KiB。即使观察到页面回收，只有预算采样时 `MemFree` 确实提高才会增加目标。保持动态宿主保护线，不能用 `MemAvailable` 或文件逻辑长度代替。8 GB 和 12 GB 机型仍需各自实机确认。

## 验收与恢复

在项目根目录运行离线用例。归档对比要求相同工作盘和配套，四核为基线，八核同时启用两项。最后一项在临时目录运行安装与切换脚本，模拟设备检查和中断，核对增量更新和恢复。不会启动访客或写入设备。

~~~bash
python3 -IB tests/test_rec_capacity.py -v
python3 -IB tests/test_fox_cpu.py -v
REC_FOUR_KIT="$OLD/prepared" REC_EIGHT_KIT="$B/prepared" \
  python3 -IB tests/test_rec_capacity.py Capacity.test_real_pair -v
YUDI_REC_COMBINED="$B" YUDI_REC_PREVIOUS="$OLD/prepared" YUDI_REC_RENEW_IMAGE="$IMAGE" \
  YUDI_REC_CHANGE=capacity python3 -IB tests/test_fox_input_pair.py Pair.test_local_update -v
~~~

上机前保留原选择记录和四核包。实际启动后按同一会话检查以下条件。

1. 核对启动项、`FKI_REC_CPU cpus=8 cpu_first=0`、[内核注册和 IRQ 采样](REC-CPU-CORE.md)、[真实绑定](REC-CPU.md)及访客 `sysctl hw.ncpu hw.memsize`。仅打印请求不能证明实收。记录八个线程的执行增量，静止时零增量不能直接认定掉核。
2. 保留 `.memory.log`、`.boot.log`、FKI 分配回执与访客读数。按[内存对账](REC-MEMORY.md)核对申请与实收，按六阶段记录说明实际回收量。退出后核实归还。
3. 同时确认宿主有进展、触控和桌面交互正常。缺 IRQ 或调度统计时标明缺项。任何线程长期不运行、桌面或宿主失去响应都停止本轮。未取得同条件实机对照前不宣称性能提升。

失败后保留本轮日志。待访客完全退出、模块不再使用后，用该包的 `recovery.sh restore` 恢复上一次启动项，核实选中的是已验证的四核配套。不可在运行中改 vCPU 拓扑或重复申请访客内存。
