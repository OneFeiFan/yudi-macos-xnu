# yudi 宿主渲染实验

**桌面实验版 A5 已完成组合验收。** 常规安装仍走原路径。这里记录的是同一套访客插件、宿主和 XnuDisplay 在 yudi 测试盘上的结果。请配套构建，单独更换一端不能复现本次验收。

## 2026-12-19 · A5 集成版

- 命令在共享环内直接编码，宿主就地读取满足条件的参数。跨界或需要保留地址的内容仍用副本。
- 宿主经原回执通道主动报告调度和完成。仍保留显式等待。控制环使用已支持的系统堆散页映射，只供两端 CPU 使用。
- [XnuDisplay](../../kexts/XnuDisplay/XnuDisplay.cpp) 按 64 字节更新有变化的显示槽内容，交付前核对完整可见区域。源在读取中变化时，沿原刷新路径重取同一交换请求。[更新与校验](../../kexts/XnuDisplay/ScanoutUpdate.h)不替代共享上屏所需的一次 GPU 复制。

两个进程通过同一张 IOSurface 观察到新像素和更新版本。[映射检查器](map-check.awk)仅用于这项最小用例的独立宿主日志。显示更新用例可在仓库根目录执行 `python3 -B -m unittest discover -s tests -p test_scanout_delta.py`。

| yudi 实机，负载 150 | Safari 240 秒 | 解锁后 Safari 90 秒 |
| --- | ---: | ---: |
| 页面帧 / WebGL 帧 | 1084 / 621 | 490 / 325 |
| 4K Main10 观测到的 x420 帧 | 439 | 446 |
| 每秒显示新帧 | 7.217 | 10.367 |
| P95 帧间隔（毫秒） | 228.0 | 224.6 |

正式记录为 `combo-ring-1219a5d`。前段包括两轮缩放、最小化和恢复。两段各播放一次 22 秒视频，中间经过动态锁屏、静置、唤醒和解锁。采集期间 4251 个新帧均为共享单拷贝。四次普通超时均恢复。与 B1 相比未观察到稳定提速，压力页首次切换多层合成仍有约三秒的长帧。


## v4 直接通信

```text
Metal → XnuCpuMetal → M2V 客户端 ⇄ 共享环 ⇄ 宿主 M2V → Vulkan / Turnip → KGSL / Adreno
                         ↑
        XnuDrm MAP / UNMAP 管理共享页
```

命令和回执沿用 M2V 记录格式，直接写入同一块共享内存。控制区 16 KiB，命令和回执各 256 KiB，每个会话共 528 KiB。大消息可以跨越多圈。读写使用 acquire/release 顺序，空闲时逐步延长轮询间隔，最长约 1.28 ms。轮询仍有延迟和 CPU 成本。

访客用 [IOKit](xnu-view.c) 打开一个 XnuDrm 连接。Linux [宿主服务](hostcall.c) 负责 OPEN、MAP、UNMAP 和 CLOSE，不接受 VirtGPU 的 ioctl，也不调用 VirGLRenderer。首次映射成功后，渲染子进程直接读取命令环。每个新缓冲绑定时，宿主通过本地套接字向该子进程交付一次 DMA-BUF 引用。这个套接字不传渲染命令、像素或完成回执。这样即使渲染子进程崩溃，宿主仍持有访客正在访问的页。此保护不涵盖宿主服务自身崩溃。

**独占设备。** `xm2v-hostcall` 需要独占 `/dev/xnu-hostcall`，不能与 `vgpu_daemon` 同时读取。默认只处理一个会话。桌面使用 `YUDI_M2V_MULTI=1`，每个会话有独立的命令环、对象表和渲染进程。用套件的 GNU/Linux 加载器时，同时设置 `YUDI_M2V_LD` 和 `YUDI_M2V_LIB`，子进程会继承加载器和库目录。宿主控制设备意外失联且仍有活动映射时，服务保留映射等待访客停止。不要在访客仍持有页面时强行结束宿主服务。

### 设备查询与并行等待

- 设备打开成功时，宿主在共享环已有的 16 KiB 控制页中发布名称、缓冲上限、视口数和线程组上限。设备族和纹理采样能力按精确参数记住首次有效答复。
- 恢复代次可以随时变化。Linux 宿主在代次推进时更新环内原子值，断开后失效。没有相应接口的宿主库继续逐次查询。旧版没有发布控制页标志时沿用原协议。
- 每个会话独立解码，提交、对象 ID 和资源释放仍有序。调度、完成和共享事件的等待可并行。忙时允许新建线程，空闲时每会话最多保留两个等待线程，超过两秒回收。
- 开启 `YUDI_M2V_TRACE=1` 后，按 PID 读取 `m2v_query`、`m2v_workers` 的累计差值。`requests` 是需要回执的命令数，`local` 是本地直接回答次数，`wait_us` 是配置采样后由客户端记录的请求到收到回执时间，含排队时间。并发等待可重叠，不能用累计等待量代替帧时间。

### 构建与离线检查

[手动工作流](../../../../.github/workflows/m2v-ring-probes.yml) 分开构建 macOS arm64e 最小程序和 GNU/Linux ARM64 宿主，产物不接入正式套件。Linux 测试模型不进入宿主压缩包。工作流不会刷写设备。两端应使用同一提交。宿主仍需要平台匹配的 Vulkan loader、ICD 和可写缓存目录。

从仓库根目录运行，依赖见下文。Linux 本机测试只用 Mesa 软件 Vulkan。模型用一个本地套接字模拟内核对 OPEN、MAP、UNMAP、CLOSE 的响应，映射使用 memfd。其余部分执行相同的环传输、渲染解码和 M2V 调用。测试不设置 `XM2V_LOCAL_FD`。

```sh
r=source/xnulinux/gpu/xnu-m2v-remote
work=$(mktemp -d)
icd=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json
bash "$r/build-host.sh" "$work/host"
bash "$r/build-ring-host.sh" "$work/ring" "$work/host/target/debug" --model
python3 "$r/check-abi.py" "$work/ring"
"$work/ring/check-ring"
python3 "$r/check-shared.py" "$work/ring" "$icd" --ring
python3 "$r/check-ring-multi.py" "$work/ring" "$icd"
python3 "$r/check-ring-queries.py" "$work/ring" "$icd"
timeout 60 python3 "$r/check-ring-loss.py" "$work/ring" "$icd"
```

在原生 ARM64 Linux 上省略 `--model` 即可只构建宿主。交叉编译时，使用下文 `YUDI_HOST_TARGET` 生成的 ARM64 宿主库并设置 `CC=aarch64-linux-gnu-gcc`。在安装了 macOS SDK 的 Mac 上从仓库根目录运行 `bash source/xnulinux/gpu/xnu-m2v-remote/build-ring-guest.sh out/guest`。实机使用输出目录下的 `cli/surface-remote` 和 `cli/release-remote`。根目录保留依赖私有动态库的开发版。两端保留 `LOADER ICD_JSON CACHE_DIR` 三个位置参数，访客最小程序可传 `- - -`，真正的驱动由宿主选择。

### 本轮结果与边界

2026-12-18，WSL x86_64 上的两次独立会话共传送 47 条命令记录（含关闭前的确认请求），BGRA 两帧和提前释放检查通过。3 个数据映射全部归还。两帧仍有两次 M2V 内部纹理回写。主动终止测试渲染进程后，等待者收到错误，访客数据可读，数据映射在 UNMAP 释放，环在 CLOSE 后释放。[验证数据](../../../../manifests/host-m2v-ring-20261218.json)

### yudi 实机记录 · 2026-12-18

macOS 单用户访客在 IOKit 连接上申请共享映射。宿主使用已装套件的 GNU/Linux 运行库、Vulkan loader 和 Turnip Adreno 725。命令从测试程序的 M2V 接口开始，没有调用正式 Metal 插件。测试期间没有运行旧 vgpu 服务。详见[实机产物哈希与计数](../../../../manifests/host-m2v-ring-device-20261218.json)。

| 会话 | M2V 记录 / 字节 | KGSL 提交与完成配对数 | 结果 |
|---|---:|---:|---|
| 默认 BGRA | 24 / 1,224 | 128 | 两帧正确，产生 1 张中间纹理和 2 次回写 |
| 提前释放 | 23 / 976 | 34 | 4,096 字节一致，触发 1 次延后释放，结束时无待处理项 |
| 设备检查完成后的 BGRA | 24 / 1,224 | 714 | 检查耗时 2,998 ms，原地绘制，0 次纹理回写 |

两组 BGRA 都检查了 67 × 41 的红、蓝两帧及每行的填充和缓冲尾部。三次会话共导入 4 个 DMA-BUF。缓冲内容的哈希、上传和回传均为 0 字节，命令和回执仍占用共享环。三次结束后 DMA16 在用量都归零，最后有 560 KiB 留在可复用缓存中。KGSL 数量包含设备能力自检，不能换算成每帧提交量。等待自检仅用于区分首次使用和就绪后的纹理路径。

首个动态链接版本在加载私有库时因 Team ID 不匹配退出，未产生 GPU 请求。独立 CLI 将相同的客户端对象链接进可执行文件，仅依赖系统 IOKit 和 libSystem。签名策略及信任缓存保持原样。实测使用本地 Apple SDK 和 ld-classic，尚未运行新版 Actions。

### 复现实机用例

只在已隔离的单用户测试访客使用。先启用启动期内核日志、池快照和带 KGSL 上下文、提交、完成与故障事件的独立 trace。确认 XnuDrm 已就绪，DMA16 可用，且没有其他进程持有宿主接口。在宿主和访客各自的产物目录先核对 SHA256SUMS。访客使用 cli/ 下的文件。

宿主每次只启动一个会话。下例中 P 指向已验证的套件，H 指向解包后的宿主目录。缓存放在临时目录。

```sh
mkdir -p "$H/cache"
export YUDI_M2V_TRACE=1 VK_DRIVER_FILES="$P/share/freedreno_icd.json"
export HOME="$H/cache" XDG_RUNTIME_DIR="$H/cache" MESA_SHADER_CACHE_DIR="$H/cache"
"$P/lib/ld-linux-aarch64.so.1" --library-path "$H:$P/lib" \
    "$H/xm2v-hostcall" "$P/lib/libvulkan.so.1" "$VK_DRIVER_FILES" "$H/cache"
```

在宿主打印 `M2V single-session endpoint ready` 后标记 trace，访客执行对应的一行。每次都等到访客返回 0、宿主输出 `renderer_error=0` 并退出，再启动下一个会话。前两次保持 `YUDI_M2V_SETTLE` 未设置。第三次仅在宿主增加 `YUDI_M2V_SETTLE=1`。如有异常，保存首故障并停载。

```sh
YUDI_M2V_TRACE=1 ./surface-remote - - -; echo XR_DONE_surface2=$?
YUDI_M2V_TRACE=1 ./release-remote - - -; echo XR_DONE_release1=$?
YUDI_M2V_TRACE=1 ./surface-remote - - -; echo XR_DONE_settled1=$?
```

[离线检查器](check-ring-device.py) 读取同一采集目录。保留内核输出 `kernel.log`、含 `event=capture_ready` 的启动记录 `capture.status` 和未覆盖的 `final.trace`。用上述回执中的会话名写入 `trace_marker`。每次保存 `<会话名>.host`（宿主标准错误）和 `<会话名>.before`、`<会话名>.after`（会话前后的 DMA16 pool_stats）。检查器按标记和上下文生命周期核对每个 KGSL 时间戳，避免把复用的上下文号算在一起。缺失、重复或丢失的事件会使检查失败。

```sh
python3 "$r/check-ring-device.py" "$capture" surface2 release1 --settled settled1
```

### 桌面实验与跨进程验证

macOS 构建机执行 `bash "$r/build-metal-guest.sh" "$work/metal"`。脚本使用相同的插件和通信对象生成 bundle 与独立 CLI。前者供匹配的测试盘桌面使用，后者用于分开验证跨进程传递。在配套的测试访客和多会话宿主上，执行 `./cli/metal-surface --linked`。CLI 直接链接插件实现，桌面是否加载已安装的 bundle 需另查。

写入进程交替清屏两次。读取进程在收到完成通知后，分别用 CPU 和 GPU 读回 67 × 41 像素，逐行校验 320 字节行距中的填充区。通过条件包括两次版本推进、读回不改变版本、两进程正常结束和映射释放。输出端的共享单拷贝只描述上屏方式。普通 BGRA 在 IOSurface 与共享缓冲间仍需同步有效像素。

## v2 和 v3 对照

v2 用 Linux 本地套接字传命令和文件描述符。v3 保留命令套接字，改用 XnuDrm 映射编号。两者只用于对照。

[上游源码](https://github.com/AFK-surf/xnulinux/tree/1a2a246e2b3532a83367b806c4cf48b8d95aa765/gpu/xnu-m2v-remote) 的命令编解码、对象表、页差分、读回、完成状态和测试源按 GPL-2.0-or-later 移植。保留原文件的 SPDX 标识及 [xnulinux 版权说明](../../LICENSE)。来源和验证范围见[本次清单](../../../../manifests/host-m2v-20261217.json)。

## 在 Linux 复现

需要 Bash、Python 3.10 或更新版本、Git、GCC、binutils、Rust nightly-2026-11-24、Vulkan loader 和可用的 Vulkan ICD。在仓库根目录运行。下例使用 Ubuntu 的 Mesa 软件 Vulkan，按系统实际安装位置选择 ICD 文件。

```sh
r=source/xnulinux/gpu/xnu-m2v-remote
work=$(mktemp -d)
icd=/usr/share/vulkan/icd.d/lvp_icd.x86_64.json

bash "$r/build-host.sh" "$work/host"
bash "$r/build.sh" "$work/pair" "$work/host/target/debug"
python3 "$r/check-abi.py" "$work/pair"
python3 "$r/check-pair.py" "$work/pair" "$icd"
"$work/pair/check-fd"
mkdir -p "$work/cache"
"$work/pair/host-release-local" libvulkan.so.1 "$icd" "$work/cache"
python3 "$r/check-shared.py" "$work/pair" "$icd" --settled
```

- 已有 steelbrain/metal2vulkan Git 仓库时，可把仓库目录作为 `build-host.sh` 的第二个参数。脚本只导出固定提交，叠加当前 yudi 源码及 0006 至 0008 补丁。依赖已缓存时还可设置 `CARGO_NET_OFFLINE=true`。Linux 使用随仓库锁定的 crates.io ash，不套用访客的 arm64e 构建设置。
- 仅检查命令接口时，执行 `bash "$r/build.sh" "$work/pair"` 和 `check-abi.py` 即可。若设置 `CC=aarch64-linux-gnu-gcc`，只生成 Linux ARM64 的客户端、用例和服务端目标文件。跨架构产物不能直接用本机 Python 加载。
- `t2.c`、`t3.c` 是保留的上游扩展用例，执行还需要由 `t2.metal` 编出的库。本轮的 `bgra.c` 只清屏和复制缓冲，不需要 Apple SDK。它覆盖普通渲染编码器和带目标尺寸的编码器，未覆盖着色器编译、真实窗口或 WebKit。

## 已有结果与边界

2026-12-17 在 WSL x86_64 上使用真实 yudi M2V 和 Mesa llvmpipe。接口声明 179 项，客户端导出逐项匹配。上游 v7 被拒绝。两条路径都在等待调度和完成后正确读到 67 × 41 的红、蓝两帧。逐像素检查通过，每行额外 12 字节未改变。另在录制后改写源缓冲，提交前释放源句柄并分配另一块缓冲，目标的 16,448 字节与预期相同。

## 方案二离线检查点

协议 v2 默认保留页差分对照。开启 YUDI_M2V_SHARED=1 后，普通缓冲在创建时多一次往返，宿主通过 SCM_RIGHTS 传递限制大小的 memfd。客户端和宿主共用这块存储，跳过逐页计算哈希、上传和完成时的差分读回。显式读回和命令传输仍存在。释放回归用例覆盖先释放句柄再收到完成通知的场景。修复见 95075f4，查询设备状态时持有访问保护，释放回调在保护范围外执行。

在 x86_64 软件 Vulkan 上，67 × 41 两帧、行距 320、映射 16 KiB 的像素和填充区均正确。哈希扫描从 32,768 字节降至 0，差分上传从 16,384 字节降至 0，差分返回从 32,768 字节降至 0。七个共享用例共发出 8 次映射授权，释放 8 次。

M2V 内部仍可能复制纹理。仅在离线实验中等能力检测完成，固定 64 × 41 和 16 KiB，行距 320 时有两次内部回写，256 时为零。不能将这个行距或等待策略套到 Adreno。原始计数见[清单](../../../../manifests/host-m2v-20261217.json)。

### Linux ARM64 构建

在上述环境另安装相同 nightly 的 rust-src、aarch64-linux-gnu-gcc 和交叉 libc 开发文件。ARM64 宿主默认使用 Cargo release，保留采样需要的符号和行号。设备部署只从本轮的 release 目录取库，避免混入旧的 debug 产物。

```sh
YUDI_HOST_TARGET=aarch64-unknown-linux-gnu bash "$r/build-host.sh" "$work/arm"
CC=aarch64-linux-gnu-gcc bash "$r/build.sh" "$work/pair-arm" "$work/arm/target/aarch64-unknown-linux-gnu/release"
python3 "$r/check-abi.py" "$work/pair-arm" --symbols-only
# 桌面共享环宿主
CC=aarch64-linux-gnu-gcc bash "$r/build-ring-host.sh" "$work/ring-arm" "$work/arm/target/aarch64-unknown-linux-gnu/release"
sha256sum "$work/ring-arm/"{libxnu_m2v.so,xm2v-hostcall}
```

客户端、宿主库、服务端和用例已交叉链接，179 项接口符号核对通过。该构建使用 GNU/Linux ABI，未在 ARM64 上运行。

### 2026-12-18 · XnuDrm 映射实验

在独立输出目录构建 v3。上面的默认命令仍构建 v2。两版在打开设备时核对版本，v3 不接收通过命令流发送的 Linux 文件描述符。

```sh
YUDI_TEST_XNU=1 bash "$r/build.sh" "$work/map" "$work/host/target/debug"
python3 "$r/check-abi.py" "$work/map"
"$work/map/check-map"
python3 "$r/check-map-protocol.py" "$work/map"
python3 "$r/check-shared.py" "$work/map" "$icd" --xnu-map

# 对应的 Rust 范围与描述符测试。使用单次 build-host.sh 生成的源码目录。
CARGO_TARGET_DIR="$work/host/target" CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0 \
  cargo +nightly-2026-11-24 test --locked --manifest-path "$work/host"/src.*/xnu-m2v-bridge/Cargo.toml \
  --lib yudi_dma16::dma16_chunks

# 使用上文交叉构建的宿主库
CC=aarch64-linux-gnu-gcc YUDI_TEST_XNU=1 bash "$r/build.sh" "$work/map-arm" "$work/arm/target/aarch64-unknown-linux-gnu/release"
python3 "$r/check-abi.py" "$work/map-arm" --symbols-only
```

**映射与回收**

开启 `YUDI_M2V_TRACE` 后，宿主为每笔已回复的 MAP 记录 `m2v_map`。用 `client` 和 `token` 关联绑定、UNMAP 与会话结束。只有 `heap=system alias=1` 才能证明系统堆返回了需要别名的物理段。还需核对后续绑定、实际像素与释放。系统堆占用不在 DMA16 视频池计数中，按 DMA-BUF inode 跨进程去重。

运行 `python3 check-map-scatter.py <模型构建目录>` 验证四个分散页和 27,672,576 字节的最坏布局。模型使用合成物理地址，实机还须核对映射与 GPU 导入记录。

1. 访客 [xnu-view.c](xnu-view.c) 沿用 [XnuDrm](../../kexts/XnuDrm/XnuDrm.cpp) 的选择器 1 和 2。MAP 按 16 KiB 对齐普通共享缓冲的总长度，低 32 位为零的请求标记会被旧宿主视为无效句柄。超过 64 MiB、指定特殊存储选项或要求专门页对齐的缓冲仍走原路径。MAP 或绑定失败直接返回失败。
2. Linux 端 [xnu-map.c](xnu-map.c) 在 OPEN 确认 `XNUDRM_OPEN_ALIAS_16K` 后，普通缓冲优先从 `/dev/dma_heap/system` 分配，逐个检查 4 KiB 物理页，只合并顺序相邻的区间。XnuDrm 为不能直接按 16 KiB 映射的区间建立别名。控制环也复用上述系统堆映射，供两端 CPU 读写。宿主日志用 role=control 和 role=data 区分用途，控制环不导入 GPU。系统堆无法打开时仍使用 DMA16，单笔分配失败直接报错。映射过程不需要 VirGL 导出，也不等待 GPU。每个活动映射只给本会话绑定一次，M2V 命令携带映射编号和逻辑长度。这比 v2 的单次授权多一次 MAP 往返，释放还需要 UNMAP。
3. [host_dma.rs](host_dma.rs) 给 M2V 提供同一块内存的 DMA-BUF 来源。M2V 可先尝试按指针导入。文件范围受分配大小限制，独占导入只接受完整文件。实际结果看 `host_backing`，纹理内部复制另看 `placement`。
4. 访客解除映射与 M2V 最后一次释放分别归还一份引用。两份都归还才释放宿主内存。关闭会话前必须先撤销访客映射并停止该会话的命令处理，迟到的 GPU 回调只操作自己持有的缓冲。

**离线结果**

在 WSL x86_64 上使用真实 M2V 和 llvmpipe。[test-xnu.c](test-xnu.c) 用第二个本地套接字和 memfd 模拟 IOKit、页转换与 DMA16。模拟器只用于测试，独立的 Linux 映射库 `libxnu_m2v_map.so` 不含模拟器。设备上不能直接使用这对测试程序。

- 67 × 41 BGRA 两帧共检查 5,494 个像素，行距 320，填充和尾部未变。两次内部纹理回写仍存在。普通缓冲提前释放用例也通过。共 3 次映射，访客和宿主各释放 3 次。传输层的页哈希扫描、差分上传和返回均为 0。两块 4 KiB 缓冲各占用一组 16 KiB，未验证实际内存收益。
- 另有 10 次模拟分配全部回收，覆盖错误会话、过期编号、页组异常、两种释放顺序、关闭后回调和失败清理。见[本轮数据](../../../../manifests/host-m2v-map-20261218.json)。

### 早期离线模型的范围

以上离线检查只覆盖模型和独立探针。依赖访客地址、回调和外部存储的接口仍有各自的适用条件。A5 的桌面和跨进程实测范围见文首。

- 只允许同一构建的可信测试进程使用此协议。上游对象编号会复用，服务端没有完整的对象类型和代次检查。上游对完成时读回的缓冲数也有上限。禁止把它用作对外服务。
