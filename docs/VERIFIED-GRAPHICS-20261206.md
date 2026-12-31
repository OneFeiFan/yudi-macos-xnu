# 2026 年 12 月 6 日实机图形源码

本页记录 12 月 6 日实机使用的版本。需要核对当时的源码和清单时，请打开[对应提交的源码快照](https://github.com/OneFeiFan/yudi-macos-xnu/tree/eb57025)。

本次测试在 yudi 上运行了 Safari WebGL、多窗口缩放与最小化、两段 4K HEVC Main10 视频，以及锁屏、唤醒和解锁。记录的 3,004 个呈现帧全部走共享单拷贝。KGSL 故障数为 0，视频池出现 47 次页组分配拒绝，解锁阶段记录到 1 次合成栅栏超时。各文件的 SHA-256 与实机加载的二进制身份见[组件清单](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/manifests/verified-graphics-20261206.json)。

| 组件 | 源码位置 | 核对依据 |
| --- | --- | --- |
| 宿主渲染器、守护进程和 DMA16 分配器 | [host](../source/graphics/host) | 三个主源文件与对应的构建输入摘要相符 |
| Anland 显示桥与共享帧 provider | [display-bridge](../source/graphics/display-bridge) 和 [scanout-provider](../source/graphics/scanout-provider) | 对照实装文件、原构建目录和头文件 |
| 访客显示驱动与宿主 writer | [XnuDisplay](../source/xnulinux/kexts/XnuDisplay) 和 [xnu-ko](../source/xnulinux/xnu-ko) | 核对实际打包的显示对象、writer 模块及共享协议源码 |
| 访客内核 FKI 接口 | [linux64.h](../source/xnulinux/xnu-patches/include/linux64.h) | 对照本轮沿用的访客内核构建记录 |
| Metal 插件与 IOSurface | [metal2vulkan](https://github.com/OneFeiFan/yudi-macos-xnu/tree/9bff44ab599ad94904f116ed48c3e9163eabacee/source/graphics/metal2vulkan) | 核对插件源码、头文件、签封前后的构建与加载记录 |
| Turnip | [turnip](https://github.com/OneFeiFan/yudi-macos-xnu/tree/9bff44ab599ad94904f116ed48c3e9163eabacee/source/graphics/turnip) | 对照实装驱动的编译依赖和链接对象记录 |
| Rust 显示桥和 Metal2Vulkan 依赖 | [xnu-m2v-bridge](https://github.com/OneFeiFan/yudi-macos-xnu/tree/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/gpu/xnu-cpu-metal/src/xnu-m2v-bridge) 和 [修改后的依赖源码](https://github.com/OneFeiFan/yudi-macos-xnu/tree/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/gpu/xnu-cpu-metal/src/m2v-vendor-local) | 在保留的工具链上重建，整个 33,977,376 字节的库与实机文件 SHA-256 相同 |
| 首故障诊断 | [diagnostics](../source/yudi-integration/diagnostics) | 发布实装采集脚本及其启动依赖。本轮正常完成，故障处理分支未触发 |

## Rust 依赖与构建

构建时 Rust 显示桥与 `m2v-vendor-local` 为相邻目录。先取 [Metal2Vulkan 上游版本 d9236a8](https://github.com/steelbrain/metal2vulkan/tree/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5) 的完整源码，再将本仓库 `m2v-vendor-local` 下的同名文件覆盖到该目录。这里提供 34 个有改动的完整源文件。实机库使用 Rust 1.100.0、Clang/LLVM 21、Darwin ARM64 标准库和 macOS 26.1 SDK。

在已配置 Darwin 交叉编译器、链接器和 SDK 的环境中，进入 `xnu-m2v-bridge` 执行 `cargo build --locked --release --target aarch64-apple-darwin`。本次重建使用的动态库安装名为 `@rpath/libxnu_m2v.dylib`，最低系统目标为 macOS 14.0。构建者需提供相应工具链。其他组件的证据范围见上表；这次没有从全新环境重建整套宿主、访客或启动盘。

Android FKI 内核源码位于独立的[内核仓库](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source)。设备专用启动路径、访客系统镜像和现场日志保存在本地。
