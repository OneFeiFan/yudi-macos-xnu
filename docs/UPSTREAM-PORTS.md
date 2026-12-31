# yudi 上游移植清单

## 2026-12-31 独立盘集成

当前开发内核完整应用 0032 至 [0034](#0034-内存压缩)、FKI 内存与宿主事件改动。[重链接工具](../tools/gpu-native/build/relink-k27.py)只用于同轮同配置对象的增量更新。[原生 KC 装配](../tools/gpu-native/build/native-kc.py)按固定顺序链接 XnuCPU、XnuDisk、YudiGpu、XnuDisplay、XnuEAN、XnuInput 和 XnuEthernet，保留 NFS 与签名校验。新内核、KC 及全部宿主组件的摘要见[开发基线](../manifests/native-components.json)。首次安装和早期 WindowServer 退出见[新盘记录](../tools/gpu-native/launch/README.md#新盘首次安装)。

### Preboot 卸载顺序

**0032 曾经漏编。** 2026 年 12 月 31 日的 `kit-598d400d049dfebb` 运行 63 分钟后发起关机，第一轮卸载了 Preboot，随后 `launchd` 以总线错误退出，内核 panic，结果为 `halt-unconfirmed`。旧版重链接工具把 0032 写入了 `vfs_syscalls.c`，但固定的重编清单遗漏了这个文件，链接仍用旧对象。新版从补丁中提取改动的源文件，并保留受头文件影响的编译单元。本轮重编 12 个单元，已核对 `kernel.filelist` 选中新的 `vfs_syscalls.o`。

**同一工作盘实测。** 换包前 `kit-86d8a69be0c0ff6e` 第一轮卸载了 Preboot，这次也正常退出。换包后 `kit-b472c9ff863c6538` 登录 Finder，随后记录 `unmount(1) /System/Volumes/Preboot skipped`，到 `unmount(0)` 才卸载 Preboot。APFS 挂载数归零，访客停止，加载器退出码 0，四个模块已卸载，橙狐回执为 `returned / none`。已确认卸载顺序改变，长时间运行后的关机稳定性尚待验证。

## 2026-12-31 访客 KC 签名校验

**已移除旧信任补丁。** 主仓 `0938318` 的 [0003 启动补丁](../source/xnulinux/xnu-patches/0003-linux64-boot-without-iboot.patch)曾改变程序执行、库验证和内存映射遇到签名拒绝时的处理。现行源码保留 XNU 的判定和原有信任缓存加载逻辑。旧版由 Git 历史保存，补丁文件 SHA-256 为 `f5de437042f06ea7e2533a86b8e417ee4c89878206dfa1060b7aaa69dd5dc0ea`。增量构建发现旧逻辑残留时，会在写回前报告具体文件。

**实机依据。** 新编 KC 的 SHA-256 为 `fbff7651232375d99d3b91ea4db21fd0118a17ad17ea9e6466bab5f661d7cfba`。使用 12 月 31 日的 XnuDisk 和网络驱动修复、原运行包的 `trustcache.bin` 及 26B123 工作盘副本，从 OrangeFox 启动后看到了桌面和 Dock。WindowServer、Finder、Dock 均在运行，关机时访客正常卸载系统卷并退出。该次启动未包含 0033。当前补丁序列在初次和增量应用后，涉及签名处理的三个 C 文件均与实测源码逐字节一致。

**复核条件。** 本次只验证了上述组合进入桌面，未对照启用旧补丁的版本，也未覆盖全新系统盘、其他系统版本及所有应用。后续若同一程序稳定复现加载失败，先核对实际加载的 KC、系统版本、信任缓存与签名拒绝日志。没有对应证据时不恢复旧逻辑。

## 0034 内存压缩

**补丁随附记录。** 板级配置 `MASTER.arm64.bcm2837` 源自嵌入式系统，启用了 `jetsam`、`freeze` 和 `config_secluded_memory`，苹果的 `MASTER.arm64.MacOSX` 均没有。原内核在内存不足时先结束程序，没有可结束的程序就 panic，此时压缩器仍为空。去掉这三项后，1 GiB 内存写入 1.6 GiB 并读回，内容全部正确，1,032 MiB 压缩为 270 MiB。写入 2.4 GiB 同样正确。`bench.py` 的五个场景均已通过。**随附记录未覆盖平板和交换文件。** 没有加入苹果配置中的 `encrypted_swap`，交换文件不加密。

该改动影响所有编译单元，必须完整编译内核。`relink-k27.py` 发现基础源码的配置不同时会停止。

**本地验证。** XNU `86427bc2` 在虚拟 ARM 机器上分配 1,024 MiB，写入 1,600 MiB，压缩器将 1,032 MiB 存入 270 MiB。逐页读回错误数为 0，访客正常停机。只运行了内存场景。平板版七驱动 KC `f563d9f2` 已离线检查，虚拟机使用同一内核和测试专用驱动集合。

**平板实测。** `kit-18d3a56ebf89883c` 用 KC `f563d9f2` 在 12,608 MiB 实机进入 Finder。桌面空闲时压缩为零。按 64 MiB 逐块填入重复数据，累计分配 3,776 MiB 时停止。此时 `vm_stat` 报告压缩 8,718 次，压缩器存放 8,703 页，占用 1,831 页。按 16 KiB 每页折合 136.0 MiB 压到 28.6 MiB，节省约 107.4 MiB。释放测试内存后，解压从 15 次增至 1,726 次。两次交换用量均为零。本次验证压缩及解压计数，未测交换文件和逐页数据一致性。随后收到正常关机和返回橙狐的回执。

## 2026-12-30 XNULinux 主分支复核

将 `1b3b8f8` 至 `e1aacf6` 的 13 个提交与当前 yudi 源码核对。采用 `e5dd545` 的 [NECP 策略匹配修复](../source/xnulinux/xnu-patches/0033-linux64-necp-signing-identifier-without-an-application.patch)。策略只提供签名标识时也核对该标识，应用 UUID 与签名标识同时存在时仍逐项匹配。用固定 XNU 源码验证了补丁重放和 13 组匹配条件。本次校验范围是源码，设备和配套 KC 沿用实装版本。[上游提交](https://github.com/AFK-surf/xnulinux/commit/e5dd545f0ff7456d614d237709841d855dbf0a63)

- `88decfe` 的断言构建选项已在仓内。
- `d307e0f`、`ec49a11` 面向其他 FKI 页表布局。yudi 实装配置为 39 位、三级页表。
- `1a2a246` 处理 Aff2 编号冲突，当前八核的低 16 位已经各不相同。`e1aacf6` 处理在 EL0 运行的内核，当前托管内核运行在 EL1。
- `41e8e90` 涉及上游 free-kc 和 Venus 的编译入口。`4c58c38`、`4dd4027` 涉及不同的访客配套和受保护媒体。`3d2b818`、`ed27e1a`、`3230df3`、`dd27824` 依赖上游显示、音频或 USB 接口，yudi 现有运行链保持当前配套。

## 2026-12-27 FKI 访客分段内存

[本轮实现与限制](FKI-EXTENTS.md)移植了[一加平板项目的 XNU 空洞排除补丁](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/8ba1bacd308cd8c9f370867ffa0f331450a854c4/kernel/patches/xnu-12377.121.6/local/feat-macos-memory-window-kernel-policy-and-GPU-stack-work-fo.patch)，保留原补丁的作者、APSL 和 UniXNU 来源。yudi 的物理页由 Linux 分配，移植时增加配套加载器校验、显式空洞列表及 DMA 导入检查，去掉裸机物理内存探测。

已对照 [XNULinux 的 13 笔更新](https://github.com/AFK-surf/xnulinux/compare/1b3b8f868e619cb87562ab4b2666a0a8e3b4e723...e1aacf6ce3018139ac3457b0e540056818fd3af1)。上游四级页表窗口与当前 39 位三级页表不同。共享音频缓冲没有 GPU 围栏和页撤回协议。跨 Aff2 集群及 27.3 组件变更需要配套迁移，本轮没有随内存改动引入。Android 内核仍固定在 `82bdfaa`，xnuDroid 对照点为 `12c15bd`。

## 2026-12-18 宿主 M2V 直接通信

[单会话命令环](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/gpu/xnu-m2v-remote/README.md) 使用 XnuDrm 建立共享映射，渲染命令和回执直接经过共享内存。独立宿主不链接 VirGLRenderer，未替换桌面服务。Linux 模型已验证跨进程像素、回收和渲染进程退出，仍待实机验证。[本轮结果](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/manifests/host-m2v-ring-20261218.json)

## 2026-12-18 宿主 M2V 映射

[方案二映射实验](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/gpu/xnu-m2v-remote/README.md) 复用 XnuDrm 的 MAP 和 UNMAP 语义。Linux 双进程模型通过普通缓冲的像素与提前释放检查。独立的 DMA16 映射库已在 GNU/Linux x86_64 和 ARM64 链接，仍需实机验证。默认构建和设备保持原样。[验证数据及边界](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/manifests/host-m2v-map-20261218.json)

## 2026-12-17 宿主渲染实验

[方案二的离线移植](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/gpu/xnu-m2v-remote/README.md) 补入此前遗漏的命令传递目录。两个 Linux 进程间已验证普通 BGRA 清屏、共享缓冲和异步释放。Linux ARM64 已交叉链接，尚未实机运行。默认实机套件未变。[来源和范围](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/manifests/host-m2v-20261217.json)

## 2026-12-12 实机候选

本次候选基于 [57afb7d](https://github.com/OneFeiFan/yudi-macos-xnu/commit/57afb7de8bb9de0b729b65a14c9a1dfa5ec09c55)。运行目标是 Android 5.10 宿主、Linux 4 KiB 页、EL1 托管的 Darwin 26 访客和 16 KiB VM 页。显示继续使用共享 DMA-BUF 单拷贝。见[实机结果、配套部署与仍存在的限制](DEVICE-20261212.md)。

## 参考版本

| 源码 | 采用范围 |
|---|---|
| [AFK-surf/xnulinux · 1b3b8f8](https://github.com/AFK-surf/xnulinux/tree/1b3b8f868e619cb87562ab4b2666a0a8e3b4e723) | 主要上游，采用 EL1、虚拟内存、输入、磁盘和 GPU 桥的兼容部分。 |
| [Dere3046/xnuDroid · 12c15bd](https://github.com/Dere3046/xnuDroid/tree/12c15bdf492f170f9a3617abcd5c7369cfe4e4fc/patches) | Android 物理映射布局、用户栈、结束托管运行和无原生 vfork 时的兼容处理。 |
| [yzddmr6/onepluspad-2pro-macos · 38402cf](https://github.com/yzddmr6/onepluspad-2pro-macos/tree/38402cfe6c13f6b12df8ea68de5b5f62a873fa26/kernel/patches/xnu-12377.121.6/local) | 按 k27 的系统调用和编译配置移植 Darwin 26 通用补丁。 |

yudi 有独立的 Git 历史。更新时对照这些固定提交审阅增量，同时核对本仓库的源码覆盖目录、协议头和构建脚本。仅更新源仓库的提交号不会改变本地驱动。

## 补充参考 · iDroid

见 [yudi 组合测试和实际呈现计时](DEVICE-20261213.md)。

[tiann/iDroid](https://github.com/tiann/iDroid) 在 Android 上运行 iOS，使用面向 macOS 访客开发的 [reims-vgpu](https://github.com/steelbrain/reims-vgpu)。它通过宿主上的 metal2vulkan 执行 Metal 命令。yudi 在访客侧翻译，再通过 XnuDrm 将请求交给宿主。两个项目的驱动接口不同，此处只对照设计，未引入 iDroid 代码。

- **提交和显示分开计时**。[iDroid 的测量脚本](https://github.com/tiann/iDroid/blob/main/gpu/perf/drag.sh)分别统计合成器提交和 SurfaceFlinger 呈现。yudi 的 `frames.csv` 只记录显示桥成功提交的新帧。比较流畅度时还要看 Android 图层的实际呈现间隔，保留长帧，并单列静止时的重复帧。
- **保留缓冲所有权交接**。[显示协议](https://github.com/tiann/iDroid/blob/main/kernel/display_link.h)只传一次缓冲句柄，逐帧传序号和同步栅栏。[GPU 协议](https://github.com/tiann/iDroid/blob/main/kernel/gpu_link.h)仍有 GPU 复制到显示缓冲的路径。yudi 的 blit 同时完成缩放和通道转换，源槽位必须等最后一次读取结束才能回收。
- **把详细追踪移出常规路径**。参考[宿主日志分级](https://github.com/tiann/iDroid/blob/main/gpu/README.md#measuring-frame-rates)。yudi 的 vGPU 守护进程使用 `-vv` 保留请求失败和压力提示，临时使用 `-vvv` 才逐条记录成功请求。首故障采集独立运行。
- **按机型判断**。[Adreno 740 记录](https://github.com/tiann/iDroid/blob/main/docs/gpu/adreno-740-turnip.md)里的压缩设置、滚动帧率和[帧性能提示](https://github.com/tiann/iDroid/blob/main/gpu/host/frame_hint.hpp)的收益需要分别评估。yudi 使用 Adreno 730，不能从其他手机的滚动数据推断 Safari、4K 或锁屏的性能。

## 内核和设备

[补丁目录](../source/xnulinux/xnu-patches) 按文件名排序。保留 0001–0005，后续编号有意跳过不适用的上游补丁。

| 编号 | 内容 |
|---|---|
| 0006、0007、0009、0010 | 宿主 RAM 缓存属性、通用定时器归属、内核下方的物理映射、CPU 编号验证。0009 对照 xnuDroid 0007 和 xnulinux 0009。保留 yudi 的虚拟定时器和 CPU 数量上限。 |
| 0015–0020、0022 | 修复工作队列误唤醒、EL1 抢占、跨地址空间复制和磁盘调用。缩短时间查询路径，调试器自旋时让出执行资源。自适应空闲轮询默认关闭，显式设置 `linux64_idle_poll_us` 时上限 200 微秒。 |
| 0023、0024 | 映射分散的宿主页。没有输入源时停止无效读取。 |
| 0025、0026 | 补充 CLOFORK、fchflagsat、联合挂载的卷查找和 nullfs。沿用 k27 的 atflag 参数，未引入该基线没有的 fsctlat。 |
| 0027–0029 | 以宿主调用 992 结束当前托管运行。对齐 arm64 最终入口栈，计入 dyld 追加的头指针。仅缺少原生 vfork 时以普通 fork 实现旧入口，父进程不会因此等待子进程 exec。 |

宿主模块还采用了 [FP/SIMD 保存修复](https://github.com/AFK-surf/xnulinux/commit/7cbec71)。一个访客 CPU 发生致命退出时，唤醒其他运行中的 CPU，按 yudi 的 CPU 绑定转换编号。`soc_name` 默认为 Apple Virtual，`dram_type`、`dram_vendor`、`disk_medium` 均为可选参数。磁盘保留短写重试及同步逻辑，按 GPT 识别 512 或 4096 字节扇区。输入驱动和工具配对支持像素与水平滚动。

## GPU 传输和图形接口

[上游 #197](https://github.com/AFK-surf/xnulinux/pull/197) 允许一个 16 KiB 访客页引用四个物理位置分散的 4 KiB 宿主页。普通缓冲不再必须找到连续的四页。这里没有扩大固定内存池，仍受实际内存、映射表和协议上限约束。

1. 新 XnuDrm 在 OPEN 时请求能力，守护进程在创建上下文时核对渲染器。能力按连接记录。旧客户和缺少配套接口的渲染器沿用连续页要求。
2. 允许散页的普通分配可直接使用系统堆。配套启动器也让 x420 优先从系统堆分配，保留原有后备堆及对齐快速路径。直接选择散页的单笔申请上限是 1 GiB，用于约束最坏情况下的消息长度。
3. MAP 校验地址、页对齐、总字节和范围数。仅物理范围不满足 16 KiB 对齐时建立别名。保护属性变化后仍使用原始页，UNMAP 和中途失败都会释放映射。别名窗口是地址范围，不会预先分配同等物理内存。
4. 合成和上屏沿用 yudi 现有链路。散页只改变内存映射，不能据此判断屏幕帧率、视频峰值或锁屏动画。

Metal 前端和 Rust 桥成对更新。[上游 #158](https://github.com/AFK-surf/xnulinux/pull/158) 中移入的接口包括间接绘制和调度、深度裁剪与偏移、三角形填充、可见性结果、纹理复制与同步，以及采样数查询。保留 yudi 的 IOSurface 读取和成功写入后的更新标记。另合入多重采样读回、stderr 无法写入时的处理、无目录时的内存着色器缓存、网格边界及指针步长修正。

## 构建和证据

图形代码来自 [123b75d](https://github.com/OneFeiFan/yudi-macos-xnu/commit/123b75db774599014d0014f5cdc020cd4e02b9dd)。[Linux ARM64 构建](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48945635906) 和 [macOS arm64e 构建](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48945639305) 均成功。后续 [267eeac](https://github.com/OneFeiFan/yudi-macos-xnu/commit/267eeac4cf947ed97d8ca66276d8f62110341801) 更新了宿主模块和 k27 的进程入口与关机处理，未改动上述两项图形构建的输入。构建产物的有效期受 GitHub Actions 保留设置限制。

本次在独立目录中对比了从未打补丁的 k27 和原有 5 个补丁两种起点。应用全部 23 个补丁后，涉及的 73 个文件与实际编译输入一致。再次处理已匹配的补丁树时没有重写源码。模拟源文件冲突时，脚本报错且保留了原文件。

- 使用 [访客重建脚本](../source/xnulinux/scripts/vm-xnu-rebuild.sh) 处理配套的 k27 构建树。内核变大后重新求段地址。只有预链接 XML 超出容量时才压缩标签缩进，并在比较两次解析结果后再次检查段边界。保留原有驱动条目和完整性校验。
- [Metal 构建](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/build-guest-metal.sh) 在固定版本的 metal2vulkan 上先覆盖 yudi 源码，再应用 0006–0008。保留现有 arm64e 加载路径。新旧 C 头和 Rust 库不能混用。
- 本次 [构建记录](../manifests/upstream-ports-20261212.json) 列出本地离线产物与输入版本。GitHub 宿主和 Metal 工作流分别生成对应架构的组件，均不生成整张系统盘。KC 的本地离线链接使用已有的匹配 k27 构建环境。
- 离线用例可从仓库根目录运行 `python3 -B -m unittest discover -s tests -p 'test_hosted_frames.py'` 和 `python3 -B -m unittest discover -s tests -p 'test_host_receipt.py'`。输入用例位于 `source/xnulinux/tests/tools/test_xnu_input.py`。
- [四段散页用例](../tools/guest-tests/README.md#区分连续映射与四段散页)已取得同一会话的真实 MAP、完整读回和 UNMAP 回执。[实机数据](../manifests/upstream-device-20261212.json)分开记录初版组合负载和视频分配改动后的专项验证。

### 在构建机上只生成 KC

使用已准备好的独立 k27 构建树。脚本在临时目录中核对已有补丁并试应用完整序列，全部成功后才更新有变化的源码。它写入构建结果并在需要时获取 IONetworkingFamily 头文件。请勿指向有未保存开发改动的目录。以下命令从 yudi 仓库根目录执行，要求 `DVM_ROOT` 指向有工具链、SDK、k27 XNU 源码和 `out/kc/kc27.bin` 的 DVM 目录。

```sh
: "${DVM_ROOT:?set DVM_ROOT to the prepared build tree}"
export DVM_ROOT
YUDI_KC_BUILD_ONLY=1 bash source/xnulinux/scripts/vm-xnu-rebuild.sh
```

此模式在链接和核对后退出，不安装固件、不启动系统。对已有文件可只运行读取检查。

```sh
python3 -B source/xnulinux/scripts/verify-hosted-kc.py --dvm "$DVM_ROOT" \
  "$DVM_ROOT/out/k27/kc-k27.bin"
```

检查内容包括集合和驱动的 arm64e 架构、8 个驱动的可执行段、预链接条目的唯一性和 corecrypto 代码度量。输出中的 SHA-256 标识这次文件，不能用于推断实机加载状态。

## 保留差异

一加平板的裸机 SoC、电源管理、面板和启动链不适用于 Android 托管环境。xnuDroid 的分块整机 RAM、S1PIE 和 32 CPU 配置需要不同的宿主接口或硬件前提。未替换现有密码学组件、设备身份和平台策略，未自动更改 Preboot 写入策略。EL0 专用运行模式、远程呈现、整条 IOSurface 零拷贝和依赖其他传输协议的设备能力缓存不在此候选中。现有 Android 内核没有新增的 FKI 信号接口，未引入对它的强制依赖。

原文件及补丁适用各自的许可。0025 中的新增头文件保留 BSD-2-Clause-Patent 标记。一加项目的 CLOFORK、VOLFS 和 nullfs 补丁署名分别为 © 2026 yzddmr6、wuyi-levard、bigshezhang，许可 APSL-2.0。其他依赖和来源见 [上游与致谢](UPSTREAMS.md)。
