# 实机基线源码清单

12 月 6 日实装版本及其源码请参阅[实机图形源码清单](VERIFIED-GRAPHICS-20261206.md)。下文保留 12 月 5 日的基线记录。

基线日期为 2026-12-05。以下 SHA-256 是定位实机二进制及重建结果的校验值。工作区由多个子仓库和带补丁的源码快照组成。源码快照、补丁顺序、工具链和许可证需随各组件一并对应。

## 实机启用

| 组件 | 已核对的 SHA-256 | 证据范围 |
| --- | --- | --- |
| Turnip `libvulkan_virtio.dylib` | `0ad94eaee3c894b9c4a5f0d7a8c4ec01d2ec1e8ad7b1ca3ad3211c5f9dbcf0ce` | Darwin ARM64。部署散列、进程映射和 WindowServer 的私有常量与描述符回执已对应。 |
| BGRA `XnuCpuMetal` 封签版 | `f8914d34e637cb0b365d7f99386058c7732bc1881f5e7643bbee3a72cd7e8532` | 封签前产物 `d285b52ed2cc185cfe1133f3aa163c704797ac108bfbe92c36df528cabe5d164`。重封签前后已核对 Mach-O 执行区段，WindowServer 已使用 seeded BGRA 路径。 |
| BGRA `libxnu_m2v.dylib` | `20edea87a56732ddba59791f161f5cb064c5ca0d6543ed9fe1d9f7ff5506f9a4` | 对应新增首读入口，定向用例覆盖准确字节复制和失败路径。 |
| 宿主 `libvirglrenderer.so.1` | `8e9f923e62210e764b44a09fb5f1c6249d3d7d35cac0bcb076daf327afeb3ebc` | Linux ARM64。原始进程映射已核对，随后访客更新沿用同一宿主构建。 |
| 宿主 `vgpu-daemon-m2v-fence` | `f3cf75b1050667e757373716649169f177d36e1dce3d9ee82f2e43dce3fdd8a9` | Linux ARM64。宿主身份与实机 `MAP` 用例均已核对。 |
| 显示桥及桌面 producer | `5e3fa93e3cb15b2bab6de9ec552a63895178a975439453cda1a1c58e064ed6f8` | 由历史源码和构建回执对应，并核对组合结束后同一显示桥进程的可执行文件。 |
| Android Anland 消费端 | `05ed60590ab7437fa5b02a291f95fb2e80562ae95485f789fcb68db0639fb313` | 安装包与留存的 Anland 5.24 fence 候选 APK 匹配。该 APK 的完整源码提交、补丁与干净重建对应待补。 |
| Anland `display_daemon` | `89749e7891e5fc5270d12238b210404e90a6b27f30c1da3f01e119e0daf3a712` | 同一会话运行进程哈希已确认。与可发布源码和干净构建的对应待补。 |
| Android GPU 驱动 | 原厂 `msm_kgsl.ko` `71d90cc1df7da38f71c4f1277616cf1aa8cb4956761ca31b421c11eb828900be` | Android FKI 5.10.272。装载的原厂 KGSL ELF Build ID 为 `09a21574903c443ad553558e43c8558ad312416f`。联合采集读取提交、退休、抢占、IRQ 和 IOMMU 事件。 |
| XNU 宿主模块 | 配方模块 `a7de63156b564bf3fb853f0ee78360c73339e67b37f72ed2138f364f652e6674` | 装载 Build ID `b59b7541a3aa2544b5b0b263155826c35bba953b`。运行的输入、显示与 hostcall 接口有实机回执。 |
| `yudi_dma16` | 装载 Build ID `8b64e55991fb5ca8b6abf14935caeb492a99b9ad` | 组合全过程有页组、额度和回收计数。 |

## 源码和补丁顺序

### Turnip

可核实的 Mesa 版本字符串为 `26.3.0-devel`。现有 Darwin 源码快照缺少可验证的 Git 提交记录。当前重建入口复用固定摘要的既有目标对象。独立重建需固定完整 Mesa 源码快照、生成头、Darwin SDK 以及从源码编译全部对象的参数。`tu_cmd_buffer.cc` 文件头标示 MIT。

1. 使用已启用 wait-any 与宿主私有命令路径的基座。对照 dylib SHA-256 为 `acfd49997012c31bbee21cd253af3aa578f7ef094711bd5238248c591330dbcf`，`tu_cmd_buffer.cc` 输入 SHA-256 为 `a82738d4a5056a2e32a691f322ee55bfa65657b5a8d129891891c9378d3710c1`。
2. 应用动态描述符私有子流改动。下一版 `tu_cmd_buffer.cc` SHA-256 为 `da174ad5049ee1af6e44bdae979f2e890303dc8cc6b6c9645382a19c6503b341`。对照 dylib 已逐字节重建为 `4c759d9baf6363cec4c8b4d2c130160a92b7af608949e16cd189e5a39b4ce11d`。
3. 在描述符版本上应用图形常量私有状态改动，最终 `tu_cmd_buffer.cc` SHA-256 为 `204e89da89b62ae8be4ca734ec1fc9c0e1db2371107e4d0e2aac269e5f0c8169`。构建复用既有私有分配角色 `tu_knl.h` 和 pinned 链接对象。现有 `build.py` 配合 wait-any 构建配方记录了这条重建链。

源码发布时可从这三个已核实的源码快照生成两份按顺序应用的 `tu_cmd_buffer.cc` 补丁。重建校验覆盖 8 个导出、5,855 个导入、loader 依赖和 4,215 个候选签名代码页。

### 普通 BGRA wrapper 与 runtime

1. wrapper 基座为保留已停用设备代次资源所有权的版本，封签前对照为 `22c21381b5039cb548a1f03460838b05602802a892c7699b58f59552cfa2b487`。
2. Rust 外部 backing 基座为 `0ebfeed719e3778d6cebfa23e6cd5b2c4869beba125993b44d3e733220598ca8`。应用 `runtime.patch`，覆盖 `copied.rs`、`host_memory.rs`、`buffer_descriptor.rs`、bridge `lib.rs` 和 `xnu_m2v.h`。
3. 在 wrapper 应用 `wrapper.patch` 至 `XnuCpuMetalPlugin.mm`，使用配对 Rust 导出 `xm2v_buffer_new_seeded_retained_host_copy`。原有一般首读顺序继续保持。验证初始化字节、源访问完成才注册，以及 begin/end 失败时的清理。

现有构建使用 Rust 1.100.0、Clang/LLVM 21、Darwin ARM64 目标和 macOS 26.1 SDK。重建脚本分别为 `build-runtime.sh` 和 `build-wrapper.py`。独立发布需补齐 Rust vendored 源、Cargo.lock、C 头与本地链接工具的公开可获取出处及许可证。SDK 由合法取得该环境的构建者提供。`XnuCpuMetalPlugin.mm` 文件头标识 GPL-2.0-or-later。Metal2Vulkan vendor workspace 的 Cargo 元数据声明 `GPL-2.0-or-later OR LGPL-3.0-or-later`，发布时保留各 crate 与文件的许可及来源。

### 宿主 renderer、daemon 和显示桥

1. renderer 以宿主私有只读命令版本为基座，对照二进制为 `62d78bcad92339c2849b518df2a56426ec8765343ae3570fcb80e3df02378f50`。应用 `ordinary-system-page-heads.patch`，字段归属于原生 BO，且仅在符合条件的普通 system heap 上发布已验证页组首地址。
2. daemon 以宿主私有命令版本为基座，对照二进制为 `56aaaa81423f34ca6818e254ade0b451aed76366debb7ff4e6e2dfe34f242566`。应用 `ordinary-shared-one-scan.patch`，宿主调用路径校验归属和范围，复用页组并持有原 DMA-BUF FD。
3. 两件配对由同一 `build.py` 重建，验证旧产物、重新编译修改对象及检查 ELF 接口。该构建依赖已有宿主对象和工具链。virglrenderer 1.3.0 源树的许可文本在 `COPYING`。
4. 显示桥历史已证明由 `494a134dd5d377b53e166c56b937343c60a8b3a1d629c4929a546ab2492a13fc` 的对照构建，加上 `input-framing.patch` 与 `bridge-input.h` 得到 `5e3fa93e…`。Android FKI 提供 XNU hostcall、共享显示接口和 `yudi_dma16`，Android 图形环境需支持 Vulkan `SYNC_FD`。

本地 `Droid-VM/virglrenderer` 参考工作树提交为 `24ce0a629971fd8cb71a8bdb6aa8a4f11b5239de`，具有本地修改。现役重建链从经过二进制验证的两个宿主基座开始，完整上游补丁链仍需核对。 [Droid-VM virglrenderer](https://github.com/Droid-VM/virglrenderer)

显示桥、Anland 消费端和 daemon 已在组合结束后通过同会话只读核验记录版本。Anland 消费端的 `anland-acquire-fence.patch` 已在参考 HEAD 上通过适用性检查，留存产物与实机 APK 摘要一致，干净构建及签封仍需复现。参考 checkout 附带的 daemon ELF 摘要与运行版本不同，生产 daemon 的完整源码及编译输入仍待追溯。Anland 参考工作树 HEAD 为 `ddf3a846412920aa9716b9f27f338bb09af9c1b1`，根许可证 GPLv3。本地 XNU 移植工作树 HEAD 为 `aa2b47b46b6250f9374db582da3d74e1202b3f42`，按文件适用 SPDX，许可证文本位于 `LICENSES`。这两个 HEAD 仅标识当前参考源码树。 [Anland](https://github.com/SuperTurtleDev/anland) · [XNU 架构参考上游](https://github.com/AFK-surf/xnulinux)

## GitHub 构建与系统外集成

| 层级 | 构建输入 | CI 接入状态 |
| --- | --- | --- |
| Android Anland 消费端 | Anland 固定源码、Android SDK、NDK、Gradle 及构建参数。使用者指定部署设备和权限。 | 计划列入通用组件工作流的首批构建。现役 APK 摘要已固定，完整重建仍待核。 |
| 显示桥、宿主 GPU 和运行时 | Linux ARM64 工具链、Anland 生产端、Vulkan 头与加载器、renderer、daemon、本地补丁以及 ABI 约束。运行依赖配套 Android FKI、`yudi_dma16` 和原厂 KGSL。 | 首批从源码可离线重建的宿主组件接通用 CI。对照对象替换法只作为重放证据，完全重建带补丁的生产组件仍在接入。 |
| macOS 访客 | Darwin ARM64 工具链、构建者提供的 SDK、完整 Mesa 和 Rust 源码与依赖锁定、wrapper 源、签封步骤。 | 现有固定对象重放和实机加载已核对。从完整公开源码生成全部组件和对应签封仍待接入。 |
| 系统外集成 | Android 启动及停止流程、访客引导与磁盘选择、主客协议和显示交接、诊断采集。镜像装配的本地输入与版本化源码分别固定。 | `assemble.yml` 设计为自托管 runner 手动装配。完整系统 overlay 安装与升级事务仍待接入。 |

同一构建中的组件需共享一份清单，记录源码、补丁、工具链、产物摘要和各层 ABI。项目根目录以单独的 GitHub 发布仓库组织这些内容。本机参考工作树以及原厂组件的标识用于追溯与环境要求。

## 运行资产、恢复点和干净构建

备份位置列以类型标识。实机路径、备份地址、原始回执和个人数据保存在发布目录之外的私有索引中。

| 层级或资产 | 来源与许可线索 | 已有实机回执 | 备份位置 | 从干净环境构建 |
| --- | --- | --- | --- | --- |
| Android 启动和 Magisk Action | 项目启动脚本及 Action 包装。核验脚本作者和逐文件许可。 | 现役启动器核过摘要，实际从加载访客到宿主和显示桥就绪。Magisk Action 入口待实机验收。 | 私有启动配置副本和摘要。 | 普通启动脚本待参数化，Action 包装需测试模块打包、点击启动和重复点击的处理。 |
| Android Anland 消费端 APK | Anland 仓库及安全 fence 分支的本地覆盖。保留 GPLv3 与各依赖声明。 | 当前会话 Activity 启动、SurfaceView 和组合画面均有回执。现役 APK 摘要与留存候选一致。 | 私有 APK 候选与原签名方式。 | 需固定 Gradle、SDK、NDK 与源码补丁。签名和源码构建的对应待补。 |
| Anland `display_daemon`、显示所用 producer 和桥 | Anland 源码、项目的 Darwin 桌面 producer 与 `input-framing.patch`。按各文件来源落实许可。 | 当前共享 fence 与 GPU blit 已验证。daemon、producer 和 APK 已核二进制身份。 | 私有桥备份以及 chroot 配套目录。 | 待固定同一协议版本和全部构建输入。 |
| Debian ARM64 chroot 与宿主 Vulkan | Debian 用户空间包、Vulkan loader、Turnip ICD 和项目的启动与 namespace 配置。保留包来源和各自许可。 | 宿主和桥从两套已有 namespace wrapper 启动，并实际使用 Freedreno ICD。 | 私有脚本副本，用户自行保留并管理 rootfs。 | 待整理可复现包清单及独立 rootfs 构建，含 loader、ICD、库及 bind 所需设备。 |
| Linux FKI 和原厂 KGSL | Android ARM64 FKI 5.10.272 与原厂 `msm_kgsl.ko`。Linux 和厂商部分分别核对来源。 | 既有宿主内核与原厂 KGSL 本轮持续使用，联合诊断可读 KGSL 事件。 | 私有宿主构建记录，设备维护者自行保留原厂组件。 | FKI 候选源与实际镜像的重建对应需逐项核验。原厂 KGSL 为用户环境依赖。 |
| `yudi_dma16` 16 KiB 分配模块 | 项目 Linux 模块覆盖层，实机活跃 Build ID 前缀 `8b64e559`。源码与 FKI 基线的差异另行固定。 | 实机读取页组、配额和压力序号，并在组合负载中实际触发分配与回收。 | 私有模块版本回执和长期构建源。 | 待冻结模块生成输入、内核配置和外部模块 ABI。 |
| XNU 宿主模块及访客引导 | XNU 移植模块、boot 配方及用户环境提供的内核缓存、trust cache 和磁盘输入。按各源码与依赖的许可处理。 | 访客冷启动成功并注册 hostcall、共享 framebuffer 及网络接口。 | 私有 boot 配方和用户自有的输入，通过用户维护的身份清单恢复。 | 公开部分需把平台、磁盘和引导参数变成外置输入，待测试从私有依据装配。 |
| 访客系统、磁盘与图形 bundle | 用户自己的 macOS 基础镜像，配对的开源 Turnip 和 BGRA 组件按本清单构建。 | 组合验收使用可运行的恢复测试盘，访客模块有实际加载和显示回执。 | 经校验的历史冷备份和完整的上一份访客 bundle。历史镜像早于此次组件，需要用本清单更新后才是本轮基线。 | 用户镜像仅在本地或自托管环境装配。当前图形 overlay 与已验证宿主包的全面自动装配尚待接入。 |
| 网络和首故障采集 | 项目脚本，可选的访客网络初始化与联合监控。 | 可选网络在测试环境已使用，监控在组合验收后恢复并收到访客锚点与实际池样本。 | 私有网络配置，公开工具使用通用参数。 | 待分别校验离线启动、可选网络、诊断启动与停止并接入回归。 |

历史冷备份由停止的访客生成，原归档回执有压缩流 CRC 和 SHA-256。该恢复基底已退役，原回执仅说明当时的验证结果。当前使用 [66 层基础盘](BUILD-IMAGE.md)和[现行组件清单](CURRENT.md#26b123-开发基线)。

### 内核补丁及远端核对

Android FKI 的 [源码](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source)和[补丁](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/patches/yudi-fki-gki-5.10.272.patch)均已公开。[开发预发布 pre.2](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/releases/tag/yudi-fki-5.10.272-pre.2) 从该源码提交重编，附件提供 `boot.img` 和 `SHA256SUMS`。早期 `pre.1` 因缺少磁盘同步接口已撤下。`pre.2` 通过离线接口检查，未进行实机启动测试。[版本对照](KERNEL.md#如何选择内核)

分别记录 FKI 基座、板级配置、XNU 宿主模块、`yudi_dma16` 和厂商 KGSL 的来源、提交或源码清单、配置摘要、构建标识及有序补丁。远端默认分支、已有本地远端跟踪引用和当时构建的实际工作树是三项独立证据。发布前用对应的公开基座比对源码与配置，再重建同架构产物，保存差异摘要。当前可确认现役内核版本和上述已归档的模块 Build ID。内核维护工作树的 `pad6max` 提交和当时的远端引用均为 `7737c7f646063a874016b6fc04828d89befff904`，本地有工具脚本改动。Droidspaces 编排 `main` 本地和远端同为 `65f28534fe2c672ad41d1a7261f84d9c560be1df`，本地有镜像配置改动。实际 FKI 内核源码、嵌套配置及外部模块是独立输入，需各自对应到编译产物。

## 离线候选和发布前核验

- `cold-preempt-history-receipt` 是宿主 renderer 诊断改动。它记录同一 GPU 上下文的提交历史及顶层命令缓冲描述，已进行 AArch64 编译与历史重放。部署状态为离线。
- KGSL 的只读 DMA-BUF 导入方向改动已离线链接。部署状态为离线。
- 发布包以源码、相应补丁、复验夹具和每组件的许可证及版权声明为范围。macOS、原厂内核模块、SDK、测试盘和媒体文件由本地验证者通过各自渠道取得。
- 独立重建前要冻结完整输入快照，校对本地补丁层级，并把依赖工作区绝对路径的构建入口整理为从发布目录或用户指定工具链位置寻址。显示桥和消费者二进制对应、完整源码来源以及逐文件许可证审核是当前发布准备项。
