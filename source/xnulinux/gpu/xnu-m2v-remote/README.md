# yudi 宿主渲染实验

**仅供离线开发。** 这份移植让两个 Linux 进程使用 yudi 的 M2V 接口交付命令。现有 macOS 插件、实机启动配置和共享单拷贝上屏路径保持原样。此目录不参与正式套件打包。

## 本轮能验证什么

```text
对照进程 ─────────────────────────────────→ yudi M2V → Vulkan
测试进程 → 批量命令 → 本机 socketpair → 宿主进程 → yudi M2V → Vulkan
```

两条路径共用同一份宿主库和 Vulkan 驱动。客户端持有对象编号，宿主进程创建真实的 Vulkan 资源。命令可以累积发送，需要返回值时才等待答复。两端只接受启动程序传入的本地流套接字。没有 TCP 监听器，也不会自动切换到实机驱动。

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

从 `codex/host-m2v-port-1217` 接手。先把宿主已有的单一 hostcall 分发器与渲染命令流绑定到同一个可信会话。现有服务尚未接入这个实验。需要保证命令进程退出时，宿主仍持有所有访客尚未撤销的页。避免让整个设备的 hostcall 等待 Vulkan 或第二个读取者。随后验证真正的 DMA16 和 IOKit 端到端映射、实际导入方式、跨进程更新代次及最终读者释放。保留 66f8200 实机对照，确认加载新产物并全程采集首故障后再做组合验收。离线结果不计为实机通过。

- `local_context.inc` 对依赖访客地址和回调的接口明确拒绝并释放上下文。当前只接受普通缓冲和显式等待。六个上下文入口的拒绝处理已验证，不能据此宣称支持 IOSurface 导入、异步完成回调或故障后的外部存储保留。
- 只允许同一构建的可信测试进程使用此协议。上游对象编号会复用，服务端没有完整的对象类型和代次检查。上游对完成时读回的缓冲数也有上限。禁止把它用作对外服务。
- 尚未连接 macOS XnuCpuMetal、Android 宿主、Turnip / KGSL 或显示桥。三项独立的 scanout 导出也不在本轮 179 项接口范围内。没有新的平板性能或稳定性结论。
