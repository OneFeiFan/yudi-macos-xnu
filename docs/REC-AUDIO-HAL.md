# 在 Linux 构建桌面音频插件

AUDIO-18 已用真实 SDK 和 ld64 从源码交叉链接出 `XnuAudio.driver`，并回读归档检查 arm64e 接口。它与 [AUDIO-17 桌面配套](REC-AUDIO-DESKTOP.md)一起供离线检查。没有在目标系统加载插件，没有播放、录音或修改任何启动配置。

## 结果

本机输出目录为 `out/rec-audio-hal-ready/delivery/`。只保留这三份交付文件即可转移本次结果。

| 文件 | 用途 |
| --- | --- |
| `XnuAudio-arm64e-cross.tar.gz` | 插件、注册信息、构建回执、对应插件源码、补丁、脚本和许可。二进制保留可执行权限 |
| `inspection.json` | 插件及配套身份、外部依赖、服务、回调、工具和 SDK 输入摘要 |
| `SHA256SUMS` | 压缩包与检查报告的校验值 |

压缩包 SHA-256 为 `d5bda573a0481b41ac5e76bf35e9937fba50429685cf5ee656873f6b74b298b2`。包内 `XnuAudio.driver/Contents/MacOS/XnuAudio` 为 `af863c9b4ba60cc79c73048f9f33eaca173fba110adcafd44fcf40e4c79c0557`。未包含 KC、模块、工具链、SDK、磁盘或其他运行库。复现和完整校验应在主仓执行。

- [构建入口](../tools/boot-menu/audio-work/hal-ready/build.py)复用音量版补丁和原 CoreAudio 编译配方。编译出的 `XnuAudio.o` 与桌面回执 `0c961c62` 完全一致。原通用 LLD 21 不支持本对象的认证指针重定位。本次使用支持 arm64e 与 TAPI 的 ld64 956.6，直接链接原对象。
- [静态检查](../tools/boot-menu/audio-work/hal-ready/evidence.py)核对单架构 `arm64e MH_BUNDLE`、macOS 26.0 最低版本、SDK 26.1、唯一导出 `_XnuAudio_Create`、4 个动态库与 28 项实际导入及提供方。对象中的 `___dso_handle` 在链接时由当前映像提供。LLVM 21 的 `--dyld-info` 不识别指针格式 12，检查器使用 `--chained-fixups` 和 SDK 的 `mach-o/fixup-chains.h` 布局，只读对比原表中 22 个回调的顺序、指向和末端。没有改写指针。
- 校验 `XnuShm` 服务及 `XnuShmUserClient` 声明，要求上批 KC `6451037f`、宿主 `2157247a`、桥 `ec4ad9d9`、REC 播放端 `d9542049` 和同一会话脚本。安装仍关闭。压缩包正确、符号齐全均无法证明 CoreAudio 会接受并装载它。

## 本地复现

准备 [AUDIO-17 的输入与两份输出](REC-AUDIO-DESKTOP.md#离线复现)。`AUDIO_SRC` 指向 [AFK-surf/xnulinux](https://github.com/AFK-surf/xnulinux/tree/e1aacf6ce3018139ac3457b0e540056818fd3af1) 固定提交 `e1aacf6ce3018139ac3457b0e540056818fd3af1`，保留 `tools/hosted/xnu-sound/`、`kexts/XnuShm/`、`LICENSE` 和 `LICENSES/`。`DESKTOP_AUDIO` 包含上轮 `pair/` 与 `host/`，`JOINT` 包含 [AUDIO-16](REC-AUDIO-JOINT.md) 的联合桥和播放端。

需要 GNU patch、Clang 和 LLVM 21.1.8 的 `nm`、`otool`、`objdump`、已有的 `MacOSX26.1.sdk`。使用带依赖的 conda-forge Linux x86_64 工具环境 `ld64_osx-arm64=956.6=llvm21_1_he9ccf5d_7`，包摘要 `6f179349c1a25d4ab063cfd7fc6e99755bf4c9078280699073bc1e31ab31c465`，链接器摘要前缀 `a0752a10`。将 `PREFIX` 指向该环境。首个命令只接受新的输出目录。

```sh
set -eu
D=tools/boot-menu/audio-work/hal-ready
W=out/rec-audio-hal-ready/rebuilt
LD64="$PREFIX/bin/arm64-apple-darwin20.0.0-ld"
python3 -IB "$D/build.py" link "$AUDIO_SRC" "$DESKTOP_AUDIO" "$JOINT" "$SDK" "$LD64" "$W"
(cd "$W" && sha256sum -c SHA256SUMS)
python3 -IB "$D/build.py" verify "$AUDIO_SRC" "$DESKTOP_AUDIO" "$JOINT" "$W"
YUDI_AUDIO_HAL_DELIVERY="$W" python3 -IB tests/test_fox_audio_hal_ready.py -v
```

[测试](../tests/test_fox_audio_hal_ready.py)会拒绝多余、重复、非普通文件、权限错误和源码缺失的归档。指定交付目录时另用实际插件核对错误服务、缺少导入和回调顺序变化。`build.log`、`verify.log`、`test.log`、`toolchain.log` 在本机输出目录的上一级保留。本机拆分缓存的来源记录在 `external.txt`。

## 后续验收

保留独立的[手动 Xcode 工作流](../.github/workflows/audio-hal.yml)。本次没有触发远端构建。后续需在目标系统按既有策略确认插件装载、共享区映射、音量、播放、拔出后静音及休眠恢复。当前结果不会更改默认音频设备，原配套无需恢复。
