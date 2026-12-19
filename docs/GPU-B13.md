# B13 直接渲染源码

**实验性。** [安装、升级与组合验收](B13-DELIVERY.md)使用同一提交的 B13 采样版。默认套件仍为 `legacy`。此前的实机数据来自独立工作盘，新安装包的首装、升级和回退尚待实机验证。

## 选择构建

Metal 插件通过现有共享命令环把命令交给 Linux ARM64 宿主，宿主调用 Metal2Vulkan 和 Turnip。XnuDrm 负责共享映射，XnuDisplay 发布桌面，显示桥把新画面单拷贝到 Anland。Android 内核单独维护。

- **普通模式**直接使用本目录。[手动工作流](../.github/workflows/m2v-ring-probes.yml)的两个任务分别构建 macOS arm64e 插件和 Linux ARM64 宿主。二者应使用同一提交。核对 SOURCE-REVISION 和 SHA256SUMS。
- **B13 实测模式**在解包目录外还原诊断源码。使用 Git、Python 3 和本次[输入清单](../manifests/host-m2v-b13-20261219.json)。在宿主和 macOS 构建机上分别运行以下命令，后续命令在生成的目录内运行。脚本核对补丁前后的文件，源文件变化时停止。后续开发基于普通源码，历史配套在对应的归档提交上还原。

~~~sh
python3 -B tools/gpu-b13/verify-inputs.py
work=$(mktemp -d)
python3 -B tools/gpu-b13/prepare.py "$work/b13"
cd "$work/b13"
~~~

两个模式使用相同入口。在 macOS 26 上使用 Xcode 命令行工具，输出到新目录。

~~~sh
gpu=source/xnulinux/gpu/xnu-m2v-remote
bash "$gpu/build-metal-guest.sh" metal
(cd metal && shasum -a 256 -c SHA256SUMS)
~~~

在 Linux ARM64 上需要 Git、Python 3、curl、C 编译器、Vulkan 加载器和 Rust nightly-2026-11-24。宿主脚本按锁文件构建，固定 [Metal2Vulkan 上游版本](https://github.com/steelbrain/metal2vulkan/tree/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5)。本地已有该 Git 对象时，把仓库目录作为 build-host.sh 的第二个参数。依次覆盖 m2v-vendor-local 并应用 0006 至 0008、Turnip 循环补丁，只有诊断模式再应用 runtime.patch。保留上游许可及项目内各目录的许可文件。

~~~sh
gpu=source/xnulinux/gpu/xnu-m2v-remote
out=$(mktemp -d)
YUDI_HOST_PROFILE=release bash "$gpu/build-host.sh" "$out/host"
bash "$gpu/build-ring-host.sh" "$out/pair" "$out/host/target/release"
(cd "$out/pair" && sha256sum xm2v-hostcall libxnu_m2v.so)
~~~

在 Linux x86_64 上交叉编译时，另装 gcc-aarch64-linux-gnu 和该 nightly 的 rust-src。第一条构建使用 YUDI_HOST_TARGET=aarch64-unknown-linux-gnu，第二条使用 CC=aarch64-linux-gnu-gcc，库目录改为 host/target/aarch64-unknown-linux-gnu/release。实机库额外执行 aarch64-linux-gnu-objcopy --strip-debug。诊断依赖可用 python3 -B tools/gpu-b13/prepare.py --check-runtime "$out"/host/src.*/m2v-vendor-local 验证。

## 复现宿主库

`build-host.sh` 在 Cargo 的 dev 和 release 配置中开启 `trim-paths=all`。每次仍使用独立的 `src.XXXXXXXX` 和输出目录。Cargo 在计算同级路径依赖的标识时消除路径差异，rustc 同时处理二进制里的源码位置。仅在链接后去掉调试信息会留下依赖标识差异。

下面在 Linux x86_64 交叉编译两个独立的 ARM64 发布库。沿用上面的 `gpu` 变量，固定工具链、构建模式和依赖版本。只比较同一模式的两次构建。在诊断源码目录中执行时，去掉循环内校验命令前的 `#`，核对 Cargo 依赖表中的 983 个项目文件。

~~~sh
set -eu
work=$(mktemp -d)
for dir in a second-build; do
    host="$work/$dir"
    YUDI_HOST_TARGET=aarch64-unknown-linux-gnu bash "$gpu/build-host.sh" "$host"
    # python3 -B tools/gpu-b13/verify-inputs.py --arm-host "$host"
    cp "$host/target/aarch64-unknown-linux-gnu/release/libxnu_m2v.so" "$host/full.so"
    aarch64-linux-gnu-objcopy --strip-debug "$host/full.so" "$host/stripped.so"
done
for name in full.so stripped.so; do
    sha256sum "$work/a/$name" "$work/second-build/$name"
    cmp "$work/a/$name" "$work/second-build/$name"
done
~~~

[手动工作流](../.github/workflows/m2v-ring-probes.yml)勾选 `verify_host_repro` 可对普通版执行 ARM64 原生 release 双构建，默认只构建一次。交叉编译与原生构建的标准库和链接器可能不同，不能跨环境要求同一摘要。

B13 诊断版在 Linux x86_64 的两次干净交叉构建中，完整库和去调试信息的库分别通过 `cmp`。去调试信息后的 SHA-256 为 `440fa5ce61e012413713aed959f1613104ddcd2ac510168d7352f7a37c2e328b`。历史实机库仍以[实测清单](../manifests/host-m2v-b13-20261219.json)的 `16c45108` 为准。新库尚未上机。

## 离线复核组合验收记录

在原始解包目录中运行。`EVIDENCE` 应包含同一轮的 `yudi-$RUN/` 与 `xnu-native-e2e-test/first-fault/$RUN/`，`SESSION` 是对应 `baseline.log` 中的启动会话名。输出到新的私有目录。

~~~sh
python3 -B tools/gpu-b13/frame_gaps.py "$EVIDENCE" --run "$RUN" --session "$SESSION" --output "$REPORT"
~~~

报告按显示桥的唯一帧序号统计共享单拷贝、帧间隔和两段 Safari 的交付率。JSON 和 CSV 可能包含设备事件，仅在本地保存。该工具不启动设备、不生成负载，也无法判定面板刷新率。B13 实机使用的整套调度脚本、五个现场采集脚本的配套版本、窗口归因与综合评分仍待整理。仓库里已有的同名采集脚本与当晚版本有差异。

## 验证与边界

- 在原始解包目录运行 bash tools/gpu-b13/check.sh，用 C、C++17、Python 3 和 Rust 做命令与重试分支测试。摘要核对只证明输入一致。两者均不能替代实机。
- 从同一原始解包目录获取 [显示桥](../tools/build-host-display.sh) 与[访客驱动](../.github/workflows/hosted-kernel.yml)。实测 B13 重编 XnuDisplay，复用已核对的 XnuDrm 对象。别替换单独一端，保留经验证的配套与可恢复工作盘。
- [组件工作流](../.github/workflows/ci.yml)导出源码和验收工具。手动运行[安装包工作流](../.github/workflows/install-kit.yml)时可选 `graphics = b13`。设备配置、SDK、系统磁盘、原始日志和媒体均不随包分发。
- 组合负载见[验证说明](VALIDATION.md)。B13 连续交付 4149 个共享单拷贝新帧，两段 4K Main10 分别观察到 449 和 455 个 x420 帧，42378 笔 GPU 提交全部退役。锁屏解锁出现 4 次可恢复告警。两个 Safari 窗口期的桥交付率为 6.792 和 9.856 FPS，前版为 7.004 和 9.433。未证明整体提速或物理面板呈现率。多层合成切换有约 3.18 秒空档，旧访客关机异常与高负载复位恢复未闭环。
