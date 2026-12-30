# 原生组件构建与验收

## 当前范围

这份源码已合入整包补丁及其后的 Wi‑Fi 接收、内核布局、蓝牙和维护工具修复。没有再次应用补丁或先构建旧桌面的步骤。当前 [CI](../.github/workflows/ci.yml) 只做导出、语法和组件测试。单项构建成功不能证明完整运行包可由源码从零重建。现有整包装配仍依赖配套的访客输入和旧运行包中的共享文件。

## 本地独立构建

- [FKI、Boot、宿主和显示模块](../tools/reproduce/host/README.md)、[无线工具](../tools/reproduce/wifi/README.md) 和 [OrangeFox](../tools/reproduce/fox/README.md) 有独立的构建命令及输入说明。使用空输出目录，旧包只用于结果比对。橙狐需要固定的 Soong 和 Kati 文本配方。
- 对磁盘、原生显示和键盘手写笔驱动做独立编译检查时，使用 Linux、bubblewrap、LLVM 21、file 和本机开发 SDK。运行 `bash tools/reproduce/check-drivers.sh private/native-26B123/MacOSX26.1.sdk`。检查器采用标准 SDK 内核头文件，在临时内存文件系统中编译三个 arm64e 目标文件并打印摘要。没有链接、安装或设备操作。此处的摘要不能代替实装构建使用的对象摘要。
- 分开记录源码编译、成品一致性与实机验收。实装组件比对以[固定清单](../manifests/native-components.json)和该次实装留件为准。

### 2026 年 12 月 30 日的实装比对

对照 `kit-27517be01ebde929`，FKI 五项、Boot 和 OrangeFox 镜像均匹配。OrangeFox 从源码重新生成了 Soong 与 Kati 构建图，211 项规则核对通过。主仓原生清单 17 项中，16 项已独立构建并匹配。以下结果仅适用于该版本。

- **显示和输入**　21 个源码与头文件等输入符合实装记录。XnuDisplay 的独立 SDK 对象标记为 macOS 26.1，实装对应对象标记为 iOS 26.0，代码段也有差异。XnuInput 的独立检查只编译基础源码。另行应用仓内电源和唤醒处理后，生成源码摘要与实装一致，目标文件仍不一致。XnuDisk 没有单独的实装对象摘要。
- **内核**　用本轮 FKI、显示模块及其符号表重建的 `modules/xnu.ko` 整文件摘要已匹配。访客 `firmware/kc.bin` 的现有链接入口需要以前的编译对象及链接结果，尚未从零重建。
- **整包装配**　[独立入口](../tools/reproduce/host/README.md#独立装配-rec-数据)已复现 55 项共享文件。合并主清单后有 71/72 项，缺 `kc.bin`。此计数不含启动探针和基础信任材料。[启动包打包器](../tools/gpu-native/launch/package.py)仍要求固定旧归档，独立数据目录不能用于部署。

这里只保留结论。构建日志、对象文件、镜像及逐项比对表留在本机，不进 Git。

## 日常排障

先确定用户操作应产生的结果，再查实装版本和受影响的整条路径。用已有日志和源码找出最后一次正常交接与最早偏差，提前检查后续接口、时序、数据格式和出错后的释放。简单修复可直接处理。

- **启动与驱动**　对照构建产物、实际加载、设备就绪、首个真实请求、完成回执和用户可见结果。检查启动失败后能否正常释放并再次进入。注册成功只证明完成了注册。
- **网络与外设**　按同一会话或请求对照宿主与访客两侧的发送、接收和状态变化。区分设备连接、数据可用和断开后的恢复。例如宿主取得地址后，还要看访客的地址、路由和实际访问。
- **图形**　关联同一帧的提交、完成、共享源和屏幕像素，区分渲染错误与显示错误。新渲染构建仍按[完整组合验收](../tools/guest-tests/accept/README.md)执行，保留首故障采集、严重故障停载和恢复要求。

同一原因引起的关联问题可一起修。不同解释若会导向不同修法，优先用离线回放区分，再将缺失的上下游观测放进同一次实机验证。遇到相同故障且没有新证据，先检查判断依据、加载版本和采集缺口。避免原样反复换包或重试。

只复查改动及有风险的相邻行为，沿用同条件证据。复用可恢复的备份，数据或独有现场有风险时按需保全。打包、加载及正常停机所需的检查仍须完成。[源码归档与恢复](SOURCE-RELEASE.md)中的完整交付检查留到正式里程碑、准备发布或明确要求交付时。

## 需要的输入

先按[三仓配套](KERNEL.md)核对橙狐和 FKI。内核的 `source/` 已包含 FIT 改动。需要新的 ACK 构建时，按[准备步骤](REC-FIT.md#离线复现)直接导出实测源码。

在 x86_64 Linux 或 WSL 下使用 Python 3.11、Go 1.25.0、ARM64 交叉 GCC、配套 Clang、LLVM 工具与 k27 构建环境。具体步骤使用下列环境变量，建议传绝对路径。

| 名称 | 用途 |
| --- | --- |
| KIT、STOCK、TREE、NET、PEN、ROUTE、POWER、CONTROL、APP、PREVIOUS | [link.py](../tools/boot-menu/wifi/native/link.py) 校验原厂 KC、内核树和桌面对象，PREVIOUS 是与 8adfdacf 对应的 guest 输入及其上级锁文件 |
| MODULES、ACK、OLD_SYMVERS、CONTROL_MODULE | [FIT 模块](../tools/boot-menu/memory/fit/module.py) 的内核与 ABI 输入 |
| STATION | 以 YUDI_REC_SCAN=1 生成的 ARM64 站点构建输入 |
| TURNIPMETAL | TurnipMetal 9800a18 对应的干净检出 |
| ANLAND、VULKAN | 含 c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d 的 Anland 仓库、包含 vulkan 与 vk_video 的头文件根目录 |

内核构建还使用 [guest.py](../tools/boot-menu/cpu-core/halt/trace/guest.py) 与 [replay.py](../tools/boot-menu/cpu-core/halt/replay.py) 约定的本地私有目录和依赖布局。导出的公开源码不包含这些输入。内存、无线和内核链接中的分阶段投影依赖按版本锁定的源文件、测试夹具与输入清单。仅保留构建用的共享步骤。中间 KC 不能部署。

## 构建

在项目根目录准备好输入后，使用一个全新的输出目录。

```sh
bash tools/gpu-native/build/payload.sh out/native-build
```

[构建脚本](../tools/gpu-native/build/payload.sh) 也列出了每个组件的独立命令。已有同条件构建时，只重做改变的部分。更新摘要前独立检查对应二进制的来源、配套回执与功能。不要用待检目录自动覆盖[组件清单](../manifests/native-components.json)。修改清单后重新打包到新目录。

```sh
python3 -IB tools/gpu-native/build/kit.py out/native-build out/reviewed
python3 -IB tests/test_rec_wifi_native_driver.py --check-kc "$KIT" out/native-build/gpu-kc/kc.bin
```

检查 OFFLINE_PAYLOAD 摘要、NFS_LAYOUT_OK、RX_SOURCE_OK 和 NATIVE-INPUT.json。打包器逐项核验 17 个文件、内核与扩展边界、站点脚本、扫描协议、四个 GPU 导入和触控板配套回执。额外文件不会被复制。蓝牙运行时依赖、OrangeFox 镜像、Metal 用户态、磁盘和设备凭据均不在离线组件包内。

## 独立启动与未完成项

1. [原生桌面试验入口](../tools/gpu-native/launch/README.md)说明本地编译、驱动签名检查、REC 配套要求、启动和停机判定。不要直接将离线组件目录放入设备。
2. 原生驱动已在实机启动桌面。当前试验包已完成 Safari 负载 150 的 240 秒测试和 22 秒 4K Main10 前台播放。完整组合验收还需锁屏、静置、唤醒、解锁和解锁后 90 秒 Safari 与第二次 4K 播放重叠。恢复环境的永久集成也未验证。现有临时入口只在当前启动期间生效。
3. 内存工具仅允许 GRAPHICS 为 native，检测到旧服务也拒绝派生。验证实机加载的程序和摘要，再做显示与输入验收。已有探针的 19.2 MHz 计数器警告影响计时解释，单独报告，不能据此判定渲染失败。
4. [Wi‑Fi 专项检查](REC-WIFI-NATIVE.md)需要分别验证宿主关联、访客地址与默认路由和实际访问。蓝牙需另查自动回连。保留每一步的诊断记录，不能据构建结果宣布实机通过。
