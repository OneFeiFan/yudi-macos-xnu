# B13 直接渲染源码

**状态为实验性构建。** 组合验收来自带采样的工作盘。普通构建省略测量代码，默认安装和升级仍走旧的图形套件。请勿把手动构建的个别产物混入默认套件。这里记录源码复现，尚未验证新设备从零安装。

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

## 验证与边界

- 在原始解包目录运行 bash tools/gpu-b13/check.sh，用 C、C++17、Python 3 和 Rust 做命令与重试分支测试。摘要核对只证明输入一致。两者均不能替代实机。
- 从同一原始解包目录获取 [显示桥](../tools/build-host-display.sh) 与[访客驱动](../.github/workflows/hosted-kernel.yml)。实测 B13 重编 XnuDisplay，复用已核对的 XnuDrm 对象。别替换单独一端，保留经验证的配套与可恢复工作盘。
- [组件工作流](../.github/workflows/ci.yml)导出源码并构建公开组件，未将直接渲染配套接到默认安装、模块升级或发布流程。实机签名、设备配置、SDK、系统磁盘、原始日志与测试媒体均不在包内。构建机路径、编译器及签名差异可改变文件摘要，发布前要核对实装与回退路径。
- 组合负载见[验证说明](VALIDATION.md)。B13 连续交付 4149 个共享单拷贝新帧，两段 4K Main10 分别观察到 449 和 455 个 x420 帧，42378 笔 GPU 提交全部退役。锁屏解锁出现 4 次可恢复告警。两个 Safari 窗口期的桥交付率为 6.792 和 9.856 FPS，前版为 7.004 和 9.433。未证明整体提速或物理面板呈现率。多层合成切换有约 3.18 秒空档，旧访客关机异常与高负载复位恢复未闭环。
