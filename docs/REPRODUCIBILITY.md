# GitHub 构建与设备部署复现记录

> **当前 Actions 候选**请先读[免编译安装包指南](DEVICE-KIT.md)。下文的早期构建记录可能引用专用路径、旧版固件和启动参数，请勿与当前安装包混用。以包内的启动模板、摘要及安装事务为准。

12 月 12 日候选的运行包、配套条件和验收结果见[实机复现记录](DEVICE-20261212.md)。以下保留早期构建的历史记录，旧脚本中的盘路径和参数不适用于这次候选。

本轮使用公开仓库的源码和 GitHub Actions 产物，磁盘复用已经从本地备份恢复的独立工作盘。基础盘的 OCI 下载与装配沿用[已有教程](BUILD-IMAGE.md)，本轮跳过下载。

## 复现状态总览（2026-12-08）

| 环节 | 来源 | 状态 |
| --- | --- | --- |
| 访客 Metal bundle 构建 | `guest-metal.yml` Action（arm64e + 指针认证） | 已覆盖；2026-12-08 实机桌面验收通过 |
| 平板上安装 bundle | `tools/on-device` + Release 资产（`release.yml`） | 已覆盖；2026-12-09 平板端脚本实测：安装、幂等重复安装、自动重启和桌面启动均通过，见[在平板上安装访客图形 bundle](INSTALL-ON-DEVICE.md) |
| 桌面启动链 | `tools/device-launch`（验收时实际运行的脚本） | 已收入仓库；校验值按当次构建固定 |
| 宿主显示组件 | `host-display.yml` Action | 构建已覆盖；设备侧部署仍需手工或脚本 |
| Anland Android 应用 | `anland.yml` Action | 构建成功；APK 需用户签名 |
| Android 内核与 boot 镜像 | 独立内核仓库预发布 | 可用预发布镜像；逐字节重建仍待验证 |
| KC / trust cache | 从 IPSW 提取，见 [KERNEL](KERNEL.md) | 未自动化 |
| macOS 基础盘 | [BUILD-IMAGE](BUILD-IMAGE.md)，本地约 130 GB | 未在 Actions 覆盖 |

| 环节 | 证据与当前结果 |
| --- | --- |
| Linux 启动守护进程和 Magisk 模块 | [公开组件 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47722337679) 成功，产物已下载。 |
| Anland APK | [对应源码的 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47672259937) 成功；用户仍需按安装教程签名。 |
| ARM64 宿主显示栈 | [宿主 Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47722953394) 成功。归档已在电脑和平板核对 SHA-256，设备 chroot 中 daemon 和显示桥的动态库及重定位检查通过。 |
| macOS Metal 插件和 Turnip | [Metal Action](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/47723555518) 已成功。四个 Mach-O 全部只含 arm64e，动态依赖只指向包内和系统路径，归档 SHA-256 已在电脑核对。首轮暴露的 Apple lipo 参数顺序已修正。 |
| Android 内核与三个宿主模块 | 内核仓库提供已匹配的实机 boot 下载，模块按[运行组件配方](BUILD-RUNTIME.md)构建。顶层 Actions 尚未构建完整内核与配套模块包。 |
| KC、信任缓存和启动配置 | 新版 [yudi-install-kit](DEVICE-KIT.md#自动安装入口) 可在空状态目录生成三份访客文件。首次按需获取 26B123 的两个原厂成员，安装时按实际工作盘绑定。配套文件通过校验与全新平板启动是两项独立验收。 |
| 设备运行环境 | 教程列出了 chroot 需求，现有历史启动脚本仍有固定目录。首次安装所需的 chroot 创建和通用设备启动器仍需补齐。 |

宿主归档 SHA-256 为 `9b8cf0e53ae88a0f71356d722046baa30e5a100e762898c0d779dfa9e8fdc542`，源码提交为 `4c8eeccca6776f64320a54f78c3f9e62937cb1ce`。本次使用既有 Debian chroot 核对动态链接，不能据此确认全新 Android 环境已经自动配好。

## 启动配置的配对

历史成功启动器 `source/yudi-integration/host/boot/xnu.sh` 传入了 `amfi_get_out_of_my_way=1 lp-sip0=0x802`。通用启动器 `source/xnulinux/scripts/xnulinux-boot.sh` 的默认 `BOOTARGS` 也包含这两个设置，后者以十进制写作 `2050`。12 月 7 日实际部署使用的临时 `boot-probe.sh` 覆盖了默认值，只传入 `-v yudi-direct-frames=1 yudi-shared-copy-only=1 bt-transport-override=10`，漏掉了 `amfi_get_out_of_my_way=1`。

自编 XNU 补丁 `0003-linux64-boot-without-iboot.patch` 通过这个启动参数跳过 `mac_file_check_library_validation`。本轮日志中 WindowServer 是平台进程，Metal 插件是 `Team ID: none, platform: no`，与漏传该参数导致的 Library Validation 拒载相符。上游 README 中的 `lp-sip0=2` 只开放 `/Library/GPUBundles` 所需的 SIP 路径权限，不会替代 AMFI 开发参数。

候选包在本机通过 `codesign --verify --deep --strict`，这只检查签名封装。运行时日志仍显示插件为 ad hoc 签名。内核日志确认启动时装入了 trust cache，但没有记录候选插件 CDHash 是否在缓存中，因此目前不能断言该哈希已获信任，也不能把它当作本次明确拒载的原因。眼前的配置缺口是自定义启动探针没有保留历史开发启动参数。当前 AMFI 参数会广泛放宽代码签名、库加载和 JIT 检查，只适用于个人测试环境。生产配置仍需采用专用签名和自有 trust cache。[上游插件安装说明](https://github.com/AFK-surf/xnulinux/blob/v2026.12.5/gpu/xnu-cpu-metal/README.md)

完整访客归档 SHA-256 为 `28cd709d398e70afc21476964e1f2804a8178246d812036af591809a9a3edffb`，对应源码提交 `519b3e23011da5f322a5b457ad7049c5d4243a2b`。组件下载入口见[GitHub Actions](https://github.com/OneFeiFan/yudi-macos-xnu/actions)。

## 实机部署结果

12 月 7 日 08:50（中国标准时间），完整 GitHub bundle 已安装到本地备份恢复的工作盘，归档 SHA-256、`root:wheel` 属主和 `codesign --verify --deep --strict` 均通过。进程映射确认加载的是本轮 GitHub 构建的四个 host 组件。08:50:35，WindowServer PID 413 加载插件时遭 Library Validation 拒绝，内核与同 PID 的 CFBundle 记录均指向平台进程映射非平台插件。新插件 UUID 为 `AC09693E-944C-3F05-954D-01B664FDC46D`，显示桥收到的共享内容帧为零。

本轮联合采集已锁存首次异常。失败运行使用的自定义探针遗漏了历史成功配置中的 AMFI 开发参数，因此这次结果不能说明 GitHub bundle 在原开发启动配置下仍会被拒载。补回参数后的最小 WindowServer 加载验收已于 2026-12-08 完成（见下文 arm64e 一节）。新用户从基础盘部署仍需补齐 KC、trust cache 和 chroot 的生成步骤；设备启动链已收入 `tools/device-launch`，平板侧安装见[在平板上安装访客图形 bundle](INSTALL-ON-DEVICE.md)。

随后补回参数的一轮启动到达 launcher ready，但 pixel preflight 没有记录 `source_fd`、共享帧对和更新帧；工作盘仍载入旧插件，所以这不构成候选插件的 WindowServer 加载验收；这次参数修正后的重试没有安装候选包，仍使用旧插件。设备上没有适配 Android 5.10.272 的现成 APFS 写入工具。唯一找到的 APFS 内核模块面向 WSL 6.18.58.1，在设备上因 `Exec format error` 无法加载；匹配设备内核的现存 XNU 模块不是 APFS 文件系统驱动，已有 APFS 访问工具也仅支持只读。这次重试没有向工作盘写入候选插件，也没有替换当前旧插件。访客已通过 `sync` 和 `stop_run` 正常停止，Android 模块恢复到本轮测试前状态。采集记录保存在本机 `amfi-load-20261207-2200`。

## Android 控制的访客 APFS 写入验证

该流程由 Android 的 `xnu.ko` 提供文件支持的虚拟磁盘。主工作盘通过 `disk=` 传给 macOS 访客，访客的 `XnuDisk` 将其发布为内部磁盘并由访客 APFS 挂载。单独的 `hostdisk=payload.img hostdisk_rw=0` 提供只读 payload 盘，访客从 `/dev/md0` 用 `dd` 读取 payload，再写入 APFS Data 卷。[XnuDisk 实现](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp) · [Android 磁盘读写入口](../source/xnulinux/xnu-ko/xnu_main.c)

2026-12-07 的最小验证在 50 GB 工作盘副本上完成。访客单用户模式中将 `/dev/disk3s5` 以可写方式挂载到 `/System/Volumes/Data`，再用 `dd if=/dev/md0 of=/System/Volumes/Data/var/tmp/apfs-write-repro/payload-head.bin bs=1m count=16` 写入 16 MiB。写入文件的 SHA-256 与 Android payload 源文件前 16 MiB 一致。停止并重新启动访客后只读挂载该 Data 卷，读回 SHA-256 仍一致。临时副本已删除，原始 `mac2.img` 未写入。

执行 `rmmod xnu` 后 ADB 断连，设备约 38 秒后恢复。重启后 pstore 为空，boot reason 只报告 `reboot`，具体原因未确定。设备恢复后确认没有加载 XNU 或 APFS 模块，并恢复了测试前的 firmware 搜索路径。

## 2026-12-08：arm64e Rust 运行时缺少返回地址签名

- 症状：run 47955756150 的 arm64e 候选安装到工作盘后，WindowServer 反复以
  PAC_EXCEPTION 退出。崩溃报告（2026-12-08 14:05–14:10）中故障线程的栈为
  `OnceLock<Vec<metal2vulkan::metal::format::Repr>>::initialize` →
  `metal::format::repr::TABLE` → `_tlv_get_addr`，异常地址带 PAC 签名位
  （`0x003900018c6afb08`，去掉高位后落在系统共享缓存）。
- 定位：直接对比候选里的四个 Mach-O：C++ 插件有 585 条 PAC 指令
  （`pacibsp/autibsp/retab`），Rust 的 `libxnu_m2v.dylib` 只有 2 条。rustc 的
  `arm64e-apple-darwin` 目标默认不生成 PAC 代码；`-Z pointer-authentication`
  在 `compiler/rustc_session/src/session.rs` 中由 `cfg_abi == Pauthtest` 门禁，
  其他目标只会得到 "not supported ... and will be ignored" 警告。
- 修复：构建时从 `arm64e-apple-darwin` 派生一个只把 `abi` 和 `llvm-abiname`
  改为 `pauthtest` 的自定义 target JSON，保持 `llvm-target =
  arm64e-apple-macosx`，再用 `-Zjson-target-spec
  -Zpointer-authentication=-init-fini` 重编 std 和桥接库。pauthtest 目标下所有
  指针认证选项默认开启，只关 `init-fini`（dyld 自己签 Mach-O 初始化指针），
  与 DVM 的 `build-metal-bridge-macos.py` 配方一致。本地验证：同一个探测库从
  0 条 PAC 指令变为 2375 条 `pacibsp` + 2105 条 `retab` + 78 条
  `blraa/braa` + 17 条 `paciza`，即 clang 的 arm64e ABI。
- 实机验收：重建后的完整 bundle 来自 [run 48089814635](https://github.com/OneFeiFan/yudi-macos-xnu/actions/runs/48089814635)
  （归档 SHA-256 `78e993c375387de83db06ffc3ab4e3e126e64cafa4538cdbf80bedb42e4e174c`），
  事务安装输出 `YUDI_INSTALL_OK`（组件哈希与 `codesign --verify --deep --strict` 均通过）。
  桌面会话 `zero-diag-ptrauthfix-20261208-01` 的显示桥记录 `source=shared`、
  `presented=188`、`host_uploads=0`，帧记录全部为 `shared,1,0`；本轮启动后
  `/Library/Logs/DiagnosticReports` 没有新的 WindowServer 报告（最新一份仍是
  修复前 15:01 的旧报告），WindowServer 进程稳定，并抓到可见桌面截图。
  这是一次针对本次修改的最小验收；没有运行压力测试，也没有宣称覆盖全部场景。
- 安装流程缺陷（`awk '{print $NF}'` 取到文件名、交互控制台无 fail-fast、
  无空间预检、回滚后未核验）已按[安装文档](INSTALL-GUEST-BUNDLE.md)修正。
- 启用完整 ABI 后不再给 ash 打 `ash-arm64e-pointer-auth.patch`：该补丁把
  dlsym/vkGetInstanceProcAddr 返回的指针签名剥掉，只适用于无指针认证的
  Rust 代码；现在由编译器按 discriminator 0 完成认证。DVM 的
  `build-metal-bridge-macos.py` 同样使用未打补丁的 ash。
- 交付物：`guest-metal` Action 现在额外生成 4K 对齐的 `yudi-payload.img`
  和已填好哈希的 `guest-install.sh`；`release.yml` 在推送 `v*` 标签或手动
  指定运行号时，把这些资产连同工具包发布为公开 Release，平板可免登录
  下载。平板侧安装步骤见[在平板上安装访客图形 bundle](INSTALL-ON-DEVICE.md)。
