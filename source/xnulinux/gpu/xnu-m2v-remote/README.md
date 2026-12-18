# yudi 宿主渲染实验

**实验代码，尚未部署。** v4 给单个测试进程提供独立的 XnuDrm 入口。正式 Metal 插件、桌面启动配置和共享单拷贝上屏路径保持原样。现有桌面还在使用原来的渲染链路。

## v4 直接通信

```text
访客测试程序 → M2V 客户端 ⇄ 双向共享环 ⇄ 宿主 M2V → Vulkan 驱动
                         ↑
        XnuDrm MAP / UNMAP 管理共享页
```

命令和回执沿用 M2V 记录格式，直接写入同一块共享内存。控制区 16 KiB，命令和回执各 256 KiB，每个会话共 528 KiB。大消息可以跨越多圈。读写使用 acquire/release 顺序，空闲时逐步延长轮询间隔，最长约 1.28 ms。轮询仍有延迟和 CPU 成本。

访客用 [IOKit](xnu-view.c) 打开一个 XnuDrm 连接。Linux [宿主服务](hostcall.c) 负责 OPEN、MAP、UNMAP 和 CLOSE，不接受 VirtGPU 的 ioctl，也不调用 VirGLRenderer。首次映射成功后，渲染子进程直接读取命令环。每个新缓冲绑定时，宿主通过本地套接字向该子进程交付一次 DMA-BUF 引用。这个套接字不传渲染命令、像素或完成回执。这样即使渲染子进程崩溃，宿主仍持有访客正在访问的页。此保护不涵盖宿主服务自身崩溃。

**仅适用于独立最小用例。** `xm2v-hostcall` 需要独占 `/dev/xnu-hostcall`。不能与 `vgpu_daemon` 同时读取，也不能直接替换桌面启动器里的服务。只支持一个可信测试客户端，每个进程退出后会话结束。宿主控制设备意外失联且仍有活动映射时，服务保留映射等待访客停止。不要在访客仍持有页面时强行结束宿主服务。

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
timeout 60 python3 "$r/check-ring-loss.py" "$work/ring" "$icd"
```

在原生 ARM64 Linux 上省略 `--model` 即可只构建宿主。交叉编译时，使用下文 `YUDI_HOST_TARGET` 生成的 ARM64 宿主库并设置 `CC=aarch64-linux-gnu-gcc`。在安装了 macOS SDK 的 Mac 上从仓库根目录运行 `bash source/xnulinux/gpu/xnu-m2v-remote/build-ring-guest.sh out/guest`。访客库与 `surface-remote`、`release-remote` 放在同一个目录。两端保留 `LOADER ICD_JSON CACHE_DIR` 三个位置参数，访客最小程序可传 `- - -`，真正的驱动由宿主选择。

### 本轮结果与边界

2026-12-18，WSL x86_64 上的两次独立会话共传送 47 条命令记录（含关闭前的确认请求），BGRA 两帧和提前释放检查通过。3 个数据映射全部归还。两帧仍有两次 M2V 内部纹理回写。主动终止测试渲染进程后，等待者收到错误，访客数据可读，数据映射在 UNMAP 释放，环在 CLOSE 后释放。[验证数据](../../../../manifests/host-m2v-ring-20261218.json)

GNU/Linux ARM64 宿主已交叉链接。尚未运行真实 Apple SDK 构建、IOKit、FKI 页转换、DMA16、Turnip 或 KGSL。以上结果不证明实机画面、帧率、共享单拷贝或桌面稳定性。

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

在上述环境另安装相同 nightly 的 rust-src、aarch64-linux-gnu-gcc 和交叉 libc 开发文件。

```sh
YUDI_HOST_TARGET=aarch64-unknown-linux-gnu bash "$r/build-host.sh" "$work/arm"
CC=aarch64-linux-gnu-gcc bash "$r/build.sh" "$work/pair-arm" "$work/arm/target/aarch64-unknown-linux-gnu/debug"
python3 "$r/check-abi.py" "$work/pair-arm" --symbols-only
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
CC=aarch64-linux-gnu-gcc YUDI_TEST_XNU=1 bash "$r/build.sh" "$work/map-arm" "$work/arm/target/aarch64-unknown-linux-gnu/debug"
python3 "$r/check-abi.py" "$work/map-arm" --symbols-only
```

**映射与回收**

1. 访客 [xnu-view.c](xnu-view.c) 沿用 [XnuDrm](../../kexts/XnuDrm/XnuDrm.cpp) 的选择器 1 和 2。MAP 对普通共享缓冲申请整组 16 KiB 页，低 32 位为零的请求标记会被旧宿主视为无效句柄。超过 64 MiB、指定特殊存储选项或要求专门页对齐的缓冲仍走原路径。MAP 或绑定失败直接返回失败。
2. Linux 端 [xnu-map.c](xnu-map.c) 从 yudi DMA16 普通堆分配，校验每组四页并按实际顺序合并相邻区间。映射过程不需要 VirGL 导出，也不等待 GPU。每个活动映射只给本会话绑定一次，M2V 命令携带映射编号和逻辑长度。这比 v2 的单次授权多一次 MAP 往返，释放还需要 UNMAP。
3. [host_dma.rs](host_dma.rs) 给 M2V 提供同一块内存的 DMA-BUF 来源。M2V 可先尝试按指针导入。文件范围受分配大小限制，独占导入只接受完整文件。实际结果看 `host_backing`，纹理内部复制另看 `placement`。
4. 访客解除映射与 M2V 最后一次释放分别归还一份引用。两份都归还才释放宿主内存。关闭会话前必须先撤销访客映射并停止该会话的命令处理，迟到的 GPU 回调只操作自己持有的缓冲。

**离线结果**

在 WSL x86_64 上使用真实 M2V 和 llvmpipe。[test-xnu.c](test-xnu.c) 用第二个本地套接字和 memfd 模拟 IOKit、页转换与 DMA16。模拟器只用于测试，独立的 Linux 映射库 `libxnu_m2v_map.so` 不含模拟器。设备上不能直接使用这对测试程序。

- 67 × 41 BGRA 两帧共检查 5,494 个像素，行距 320，填充和尾部未变。两次内部纹理回写仍存在。普通缓冲提前释放用例也通过。共 3 次映射，访客和宿主各释放 3 次。传输层的页哈希扫描、差分上传和返回均为 0。两块 4 KiB 缓冲各占用一组 16 KiB，未验证实际内存收益。
- 另有 10 次模拟分配全部回收，覆盖错误会话、过期编号、页组异常、两种释放顺序、关闭后回调和失败清理。见[本轮数据](../../../../manifests/host-m2v-map-20261218.json)。

### 下次继续

从 `codex/host-m2v-port-1217` 接手。先用真实 arm64e 测试程序与 ARM64 宿主独立验证 v4。核对 OPEN、共享环、普通映射、实际导入方式、两帧像素和两种释放顺序。当前还无法让整个桌面直接使用这条路径。接入 XnuCpuMetal 前要处理多客户端归属、IOSurface 锁与更新代次、最后读者释放和显示桥。保留 66f8200 实机对照，加载新产物并全程采集首故障后，按项目约定执行组合验收。

- `local_context.inc` 对依赖访客地址和回调的接口明确拒绝并释放上下文。当前只接受普通缓冲和显式等待。六个上下文入口的拒绝处理已验证，不能据此宣称支持 IOSurface 导入、异步完成回调或故障后的外部存储保留。
- 只允许同一构建的可信测试进程使用此协议。上游对象编号会复用，服务端没有完整的对象类型和代次检查。上游对完成时读回的缓冲数也有上限。禁止把它用作对外服务。
- 尚未连接 macOS XnuCpuMetal、Android 宿主、Turnip / KGSL 或显示桥。三项独立的 scanout 导出也不在本轮 179 项接口范围内。没有新的平板性能或稳定性结论。
