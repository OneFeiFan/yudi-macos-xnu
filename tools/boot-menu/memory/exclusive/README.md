# OrangeFox 独占内存实机记录

2026-12-31 至 2027-01-01 在 16 GiB yudi 上验证。仅用于已有 26B123 桌面的工作盘。FKI 改动在 macOS 的 kernel-rec 仓 `patches/rec-exclusive/`，主仓保留配套模块、启动器和离线复测入口。默认打包和 Android 工作区不变。

## 独占构建的变更

新构建只由橙狐识别和早期预留提供访客内存。内核不再注册 `carve_base`、`carve_mb`、`reserve_mb`、`mapped_carve_size` 和 `carve_shm_mb`，也不创建旧 Venus 的 `/dev/fki-carve`。遇到旧固定内存参数时拒绝预留。启动器检查匹配的内核、实际池大小和宿主余量。缺少独占池时不会临时申请一块替代内存。

独占版 `xnu.ko` 和 `yudi_dma16.ko` 不编入 GPU 借页服务和导出接口，不传 `fki_loan`，也不再提供 `fki_loan_status`。显示继续使用原有共享页导入与扫描输出。Android 的 CMA、KGSL 和普通内存分配保持原样。普通启动包仍使用原来的模块和校验值。旧配对只整套回退，不混用新旧内核或模块。

**2026-12-31 独占内存首轮配套。** 下表记录 `kit-86d8a69be0c0ff6e` 当时的实装摘要。当前 A 槽改用[选择页版](#带系统选择页的橙狐)。[当前配套](../../../../docs/CURRENT.md#26b123-开发基线)与直显前的版本共用相同的 boot、选择页版橙狐和工作盘，显示回退只需换回对应的完整桌面包。更早的内核记录见[回退顺序](#回退顺序)。

| 实机核对项 | 标识或 SHA-256 |
| --- | --- |
| boot_a 写后读回 | `2ec1b2c8a115ab610dde5079cb1ae0ed89f7c9026c2da01d9742b0a85c960d30` |
| 内核 build ID | `d2a4365189e05ba839f122a5925db496b7c01767` |
| xnu.ko | `3c9ac2758eec13e77f3baa89a2884a004b1404b8f1114189a434855c7f0a13d6` |
| yudi_dma16.ko | `a8d6a494d43ed0194271440ac99e788c12231d26cd0c87709d0764f30e8a6c05` |
| 访客 KC | `ee499de4cbbf9021f30adf2085f00328e9142bdb51415918452b826454b1f522` |

- 实机橙狐识别成功，FKI 参数仅剩 `exclusive_mb=12608`。模块加载前空闲 1,395,996 KiB，保护线 1,024 MiB。交接 `runs=1`、`owned=span=0x314000000`，KC 暂存已清空。26B123 登录后新执行 `sysctl hw.memsize hw.ncpu kern.boottime`，得到 13,220,446,208 字节、8 核。Finder、Dock、WindowServer 与 SystemUIServer 均有运行回执，触控切换窗口和终端输入成功。
- 桌面时宿主 MemTotal 2,989,040 KiB，MemAvailable 约 1.43 GiB。观察期间 `allocstall_normal` 升至 199，后续两次采样未增加，`oom_kill=0`。显示缓冲占 12,288,000 字节，普通池与视频池均为零，未见分配失败。已有蓝牙组帧告警仍在。未做渲染压力测试或普通 Android 实机重启。

**离线验证。** 普通 Android、错误指纹、其他机型及 12 GiB 模拟环境均未预留。三种旧参数分别触发 `reason=legacy`。橙狐模拟启动预留 12,608 MiB，领取、互斥、释放和再次清零通过，独占期间拒绝普通申请和补段。普通启动包的四个模块重编后与原摘要一致。

## 12,608 MiB 的分配与交接

本节记录 16 GiB 机型的固定容量版。当前版本见[精简宿主](#精简宿主更大的池)。此处 1 GiB 指加载阶段实测 MemFree 下限，宿主总量还须容纳橙狐、解密、文件系统、显示和设备 DMA。原版橙狐带桌面空闲时 MemTotal 减 MemAvailable 约 1.5 GiB，CMA 共 1,096 MiB，部分可借作可移动页，二者不能直接相加。原版物理布局实测单段上限 12,668.5 MiB，按 64 MiB 向下对齐。不能把低地址保留区或设备专属内存并入连续池。

在 `arm64_memblock_init()` 前核对机型、设备树兼容串和内存盘指纹。原版橙狐的实机内存盘共 88,978,676 字节，偏移 23,760,920 处的橙狐压缩段长 63,349,120 字节，SHA-256 为 `ea51b374dd5efb32dc569e78405113bd9b038c7c2a0d95ff5ecc9bf9b4c3433c`。仅匹配后在 VFS 初始化前请求预留。解包前需剩余至少 1,680 MiB，计入可释放的内存盘页后至少 1,744 MiB。预留成功后，未显式指定大小的 dentry 和 inode 哈希表按 4 GiB 宿主规模分配，分别使用 4 MiB 与 2 MiB。未匹配或预留失败的启动沿用原有表大小。模块启动前检查实际空闲至少 1,024 MiB，且扣除空闲 CMA 后至少 256 MiB。普通 Android 不启用此路径。

宿主模块先领取并清零整段，用 `request_firmware_into_buf()` 把 KC 读入尚未使用的池尾 128 MiB 范围内。验证引导区与暂存区互不重叠，完成映像复制和最后的符号查询后清零暂存区，释放已复制的信任缓存和可选内存盘副本，再进入 XNU。没有长期扣留池尾。出现错误仍由原有模块退出与引用计数路径管理。

本机一次领取整段，`ram_mb=12544` 为扣除 64 MiB 引导对齐量的模块参数。以 FKI 交接和访客 `hw.memsize` 核对实际容量。独占池从 4 GiB 以上按 2 MiB 对齐取出，橙狐会话期间始终保留。访客退出只释放持有权，再次领取会清零。普通 Android 启动会重新判断。

## 回退顺序

回退前确认访客已正常停止、工作盘无写入、模块已退出，保留需要的现场。当前[直显包](../../panel/README.md)使用 `boot_a 95e949c6` 和 `kit-1579ce06ba0c66a7`。回退须成对恢复 `boot_a ca17d858` 与 `kit-c7324aa32b3ab677`，保留 `recovery_a 55739d3c` 和工作盘。回退版使用 13,184 MiB 连续池。`kit-a04be911459f16a0` 仅用作离线装配底包。

历史配对 `boot_a 6d102e83` 与 `kit-251d6ab3363b6f83` 曾实测领取 12,608 MiB，现已退役。不要使用转储区缩至 4 MiB 的 `007ddb78`。

下表仅记录早期临时菜单版的配对，不能直接用于当前选择页。

| 顺序 | boot_a SHA-256 | 桌面包 | 内核 build ID |
| --- | --- | --- | --- |
| 1 · 12,608 MiB | `88285cbd5bd29bd421c43cf461b9fa87615eefbe5fb90d06fad99ee40640823d` | `kit-f8d9385e96e5664a` | `9892742e105e33f7d1254853abb402efb84a935c` |
| 2 · 8,704 MiB | `86246982c7c4afc46aabf75008f756fd4cad03878d988fbd0edebcda0c53ee7c` | `kit-1dfdeb480918596b` | `59b944e020a49818a27cdce44fc23e2bb948fa69` |
| 3 · 普通启动 | `691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2` | `kit-598d400d049dfebb` | 见[普通启动配套](../../../../docs/KERNEL.md) |

- 清理前的同容量版本使用 `xnu.ko` `363e2de5463a14e2ae68e98c3fc6d2dcb41a52428b8ec35863b143a86648c297`，借页已关闭。该版确认 VFS 哈希表节省 18 MiB，桌面时 `kernel_read_file` 的 vmalloc 计数从 88,384 KiB 降至 0。
- 8.5 GiB 版使用 `xnu.ko` `9ea4c164046075de448003f3d03f1ef9f883ca9f9d34915487f67a573d47abd5`。在 `memblock_free_all()` 前申请，当前空闲下限 5,504 MiB，计入可释放内存盘后下限 5,632 MiB。加载前要求 4,096 MiB 空闲，扣除空闲 CMA 后仍须有 3,072 MiB。实测 `ram_mb=8640`、`hw.memsize=9126805504`。

## 离线构建

从主仓执行。设置好[内核工具链](../../../reproduce/host/README.md#fki-与显示模块)和 `ACK_ROOT`，再按[原生启动说明](../../../gpu-native/launch/README.md)准备同一工作盘对应的普通桌面 slot。将 `BASE_BOOT` 指向原配套的完整 boot 镜像，`BASE_SLOT` 指向包含 active.conf 和 releases 的普通 slot。输出目录须为新路径。将 12608 换为 8704 可构建新版 8.5 GiB 配对。构建路径和打包脚本会影响摘要，重建后以新包的 `active.conf` 为准。回退表中的版本须使用原配对。

~~~sh
set -eu
E=tools/boot-menu/memory/exclusive
K=../yudi-gki/kernel-rec/patches/rec-exclusive
W="$PWD/out/fox-exclusive"
mkdir -p "$PWD/out"
mkdir "$W"
JOBS=12 bash "$K/build.sh" "$W/kernel" 12608
JOBS=12 bash tools/reproduce/host/display-modules.sh --exclusive "$W/kernel" "$W/modules"
python3 -IB "$E/pair.py" "$W/kernel" "$W/modules" "$BASE_BOOT" "$BASE_SLOT" "$W/paired"
~~~

### 带系统选择页的橙狐

使用[本轮源码构建的原版镜像](../../../reproduce/fox/README.md)作为 `FOX_WORK/recovery.img`。按下列步骤替换上面三条构建和配对命令，沿用同一组 `BASE_BOOT`、`BASE_SLOT`，输出目录使用新路径。

~~~sh
FOX=../yudi-orangefox/device-yudi-native
CHOICE="$W/recovery-choice.img"
python3 -IB "$FOX/macos/choice/repack.py" "$FOX_WORK/recovery.img" "$CHOICE" "$FOX16/external/avb"
JOBS=12 bash "$K/build.sh" "$W/kernel" 12608 "$CHOICE"
JOBS=12 bash tools/reproduce/host/display-modules.sh --exclusive "$W/kernel" "$W/modules"
python3 -IB "$E/pair.py" "$W/kernel" "$W/modules" "$BASE_BOOT" "$BASE_SLOT" "$W/paired" --selector "$CHOICE"
~~~

内核按新 ramdisk 的长度和摘要识别橙狐。[配对检查](choice.py)核对同一份内存盘、启动脚本、主页、重启页及其余原版文件，把 19 项写入运行包的 `REC-INPUT.sha256`。原版的临时菜单包不能直接用于选择页镜像。更换或回退时同时匹配本槽的 boot、recovery 和运行包。

验证默认行为时，保持 `/data/adb/yudi-tools/solo` 不存在。正常解锁后在选择页点 macOS，保留本轮的 `FKI_FOX1` 预留、实际领取、`presented` 与 `YUDI_SOLO_READY` 回执。无需挂载菜单或手动打开独占开关。宿主可用内存的增量与预留给访客的内存分开计算。

### 精简宿主，更大的池

内核仓的 `build.sh` 用 `12608+` 代替 `12608` 时，输出目录含 `exclusive-lean`，`exclusive-mib` 仍为 12608，表示下限。其余步骤不变。

~~~sh
JOBS=12 bash "$K/build.sh" "$W/kernel" 12608+ "$CHOICE"
~~~

实际大小由内核在启动时决定，写在 `/sys/module/fki/parameters/exclusive_mb`。运行包据此计算 `ram_mb`，`xnu.ko` 按同一大小领取，不一致时拒绝启动。CMA 缩小后宿主的 MemFree 也会减少，因此池大于下限时，加载阶段的空闲下限由 1,024 降为 896 MiB。扣除空闲 CMA 后至少 256 MiB 的要求不变。

启动后尽早执行以下命令，避免早期日志被覆盖。

~~~sh
dmesg | grep FKI_FOX1
cat /sys/module/fki/parameters/exclusive_mb
~~~

`lean free_mib= run_mib= pool_mib=` 依次为当时的空闲、最长连续段和选定的大小。`cma=` 逐项列出专用区的原大小和保留大小，缩减前须核对实际驱动需求。实机首轮领取 13,184 MiB，但缩减转储区导致 Wi-Fi 控制器初始化失败。应保留 `mem_dump_region` 的 48 MiB，并核对 CNSS 探测结果。原理与实测范围见内核仓 `docs/building.md`。

**2027-01-01 修正版实机。** 沿用 `recovery_a 55739d3c`。选择 macOS 后还要对照 `xnu: FKI owned` 与 `span` 确认交付。

| 观测 | 结果 |
| --- | --- |
| `boot_a` 回读、启动包 | `ca17d858240625da888364387395eb5accaad6c4d60f1db75ebd6f7fa05486b5`、`kit-a04be911459f16a0` |
| `FKI_FOX1` | `early=matched`，`mem_dump_region` 保留 49,152 KiB，`run_mib=13184`，`reserved_mib=13184 free_after_mib=2169` |
| 实际领取 | `runs=1`，`owned=span=0x338000000`，启动参数 `ram_mb=13120`，另有 64 MiB，KC 暂存已清空 |
| 宿主和无线 | CMA 共 280 MiB，CNSS 探测、固件与校准通过，出现 `wlan0`。未复测连网 |
| 交接 | `status=presented`，橙狐退出前后 MemAvailable 从 1,169,996 增至 1,423,136 KiB，ADB 重连。26B123 显示锁屏，桌面进程已启动 |

普通 Android 在首轮精简内核实测 `exclusive_mb=0`，CMA 仍为 1,096 MiB。修正版的普通 Android 路径仅做了离线回放。此前已有的 `enable_irq` 与 `rcu_note_context_switch` 告警仍可见。

### 固定 Linux 的份额

内核用 `12608+2048` 构建时，Linux 固定保留约 2,048 MiB，其余交给 macOS，可由多段组成。步骤与精简宿主相同，只改这一个参数。`exclusive-lean` 记录 Linux 的份额。

`xnu.ko` 依次领取各段，总量须与启动器计算的一致，段间的空洞告知访客。KC 暂存在最大一段的末尾，第一段须容纳引导映像和初始页表。加载阶段的空闲下限由 896 降为 512 MiB，扣除空闲 CMA 后至少 256 MiB 的要求不变。

启动后核对各段：

~~~sh
dmesg | grep FKI_FOX1
cat /sys/module/fki/parameters/exclusive_mb /sys/module/fki/parameters/exclusive_runs
~~~

2027-01-01 实机 `boot_a 95e949c6` 与 `kit-1579ce06ba0c66a7` 测得 `runs=2 pool_mib=13696`，`exclusive_runs` 为 `512,13184`，`xnu: FKI owned` 为 `0x358000000`，`span` 为 `0x378000000`。若启动器报告 `insufficient host headroom`，保留完整日志并换回 `12608+` 的内核与运行包。

橙狐退出后，`rec/yudi-recovery.sh` 删除内存根文件系统中已加载的驱动文件，约 54 MiB，输出 `YUDI_SOLO_TRIMMED`。只在根文件系统位于内存时执行，重启后恢复。

本次启动记录 `ram_mb=13632`，另有 64 MiB 引导区。macOS 的 `hw.memsize` 实测 14,361,296,896 字节，含两段共 13,696 MiB。宿主 `MemTotal` 为 2,119,456 KiB。收到 `YUDI_SOLO_TRIMMED` 和 `YUDI_SOLO_ADB_BOUND`，退出阶段 `MemAvailable` 从 708,636 增至 1,013,984 KiB，净增 298.2 MiB，包含整段退出过程的变化。新内核的普通 Android 启动仅做离线回放。

依据和测试范围见内核仓 `docs/building.md`。实机已进入直显桌面并完成睡眠唤醒，未单独追踪 GPU 或显示控制器读取的页面属于哪一段。

### 离线回放

仅在改动相关路径时复测。以下使用本地 QEMU arm64、fdtput 和 lz4，`INPUTS` 目录含原始 vendor_boot.rd、recovery.rd 以及由 DT 中 linux,initrd-start 和 linux,initrd-end 顺序拼接成的 16 字节大端 initrd-range。预算模拟只对齐早期空闲量和 DMA 参数，不能替代设备的真实布局。诊断模块只在虚拟机启动。

回放选择页版时，单独准备一份模拟输入。用内核仓 `patches/rec-exclusive/fox.py` 的 `ramdisk()` 提取 `recovery-choice.img` 的压缩段作为 `recovery.rd`。仅在模拟副本中将 `initrd-range` 的结束地址加上新旧压缩段长度之差，保留原来的起始地址和尾部填充。

~~~sh
python3 -IB "$E/replay.py" "$W/kernel" "$BASE_BOOT" "$INPUTS"
python3 -IB "$E/replay.py" "$W/kernel" "$BASE_BOOT" "$INPUTS" --budget after
# --claim 只适用于固定容量。12608+ 的交付以实机 owned 和 span 为准。
if [ ! -f "$W/kernel/exclusive-lean" ]; then
    bash "$E/build-check.sh" "$W/kernel" "$W/check"
    python3 -IB "$E/replay.py" "$W/kernel" "$BASE_BOOT" "$INPUTS" --claim "$W/check/check.cpio"
fi
~~~
