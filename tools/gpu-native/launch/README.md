# 原生桌面试验入口

## 橙狐和运行包的分工

当前选择页镜像见[启动后退出橙狐](#启动后退出橙狐)。以下临时挂载步骤适用于原版镜像。

[橙狐镜像](../../reproduce/fox/README.md)提供原菜单、选包和存储检查。启用原生入口时，[activate.sh](activate.sh) 先确认原菜单及 `rec/stock.sha256` 中的文件与镜像相符，再将运行包的 [menu.sh](menu.sh) 临时绑定到 `/system/bin/yudi-recovery.sh`。解除绑定后，原菜单重新可见。这个操作不改写恢复分区。

菜单检查当前选择后转交同一运行包的 [yudi-recovery.sh](yudi-recovery.sh)。该脚本读取同目录的 [yudi-frames.sh](yudi-frames.sh) 核对出帧，收到停机请求后才调用 [yudi-stop.sh](yudi-stop.sh)。橙狐镜像中同名文件属于原始镜像清单，缺失时入口校验会失败。

## 独立盘冷启动

2026 年 12 月 31 日，`kit-269defe5864e46fa` 在已安装驱动的独立工作盘上冷启动成功。首次安装会话正常停机后释放了全部模块。新会话收到 `presented` 与 `reason=none`，WindowServer 加载了 TurnipMetal 和同包编译插件。面板显示 Finder 窗口、Dock、壁纸和实用工具图标。采样的 391 帧均为共享单拷贝，宿主上传为零。范围为 26B123 冷启动桌面，未做渲染负载或外设验收。系统介质为已准备的原始恢复盘副本。

同日，独立的 66 层新盘完成了 [Preboot 展开](../../../docs/BUILD-IMAGE.md)和[单用户初装](#从-66-层盘首次启动)。桌面包 `kit-4226137e145a7847` 冷启动到 Finder，状态为 `presented`。WindowServer 加载了同轮驱动和编译插件。面板点击退出键盘设置助理后回到 Finder。保存的 217 条帧记录全部为共享帧，宿主上传为零。新盘的专用服务已实测回应桌面状态请求，正常桌面的关机分支仅做离线验证。

同日，18 项原生组件和 55 项共享文件组成的 `kit-322a582ac8963370` 在上述工作盘上冷启动。上一会话正常停机，APFS 挂载数归零，宿主模块全部释放。新会话返回 `presented` 和 `reason=none`，26B123 的 Finder、Dock 和 WindowServer 均在运行，WindowServer 加载 TurnipMetal 和 libAdrenoCompiler。解锁后在面板上确认触摸展开 Finder 的 View 菜单、Esc 收起菜单。验收限于基本桌面交互。蓝牙组帧错误和键盘启动告警见[蓝牙记录](../../../docs/REC-BLUETOOTH.md)及[键盘记录](../../../docs/REC-KEYBOARD-COVER.md)。

同一工作盘上的 `kit-598d400d049dfebb` 沿用 KC `ee499de4`。带 `WIFI-ONCE` 的独立启动包在显示端就绪后、切换固件路径前，先启动 QCA6490、扫描服务和虚拟 DHCP。启动记录中 `wifi_armed` 只表示服务就绪，`wifi_unavailable` 时仍可离线进入桌面。连接由 [macOS 菜单](../../../docs/REC-WIFI-NATIVE.md)发起。实机已进入 Finder 并从菜单扫到热点。

切换前，上一会话在关机卸载数据卷期间出现 `initproc exited`，停机回执为 `halt-unconfirmed`。恢复后首次加载遇到 `oom64`，实收 2176 MiB，未进入访客。重启橙狐后同包实收 8448 MiB，工作盘未换。遇到类似情况先看[连续内存记录](../../../docs/REC-ALLOC-READBACK.md)和启动阶段，区分模块分配失败与无线启动失败。

这些版本使用临时菜单，不写 Boot 和恢复分区。平板重启回橙狐后，等数据卷就绪，确认当前选包和实际工作盘无误且访客未运行。在原菜单状态下执行当前版本的 `rec/activate.sh enable`，看到 `YUDI_NATIVE_MENU_READY` 后通过“重启”里的“macOS · 独立启动”进入桌面。若原生菜单已启用，不要重复绑定。

## 实机边界

在 26B123 的工作盘上，宿主能等到 XNU 注册 GPU，访客报告 Adreno 730，共享显示池已建立。首次运行没有产生有效的桌面帧。系统拒绝 `MTLCompilerService` 读取 `/Library/GPUBundles/TurnipMetal.bundle/Contents/Resources/libAdrenoCompiler.dylib`，随后 WindowServer 退出。主驱动和编译插件均通过签名检查，两个 CDHash 也已存在于实机加载的信任缓存中。

**首版插件加载方式未通过实机验收。** 保留隔离和签名检查。不要在其他工作盘重复安装这个故障组合。上游[打包脚本](https://github.com/yzddmr6/onepluspad-2pro-macos/blob/7e6ee045c7da64aacc8f24fb7ec8e6a7ea2e34e0/tools/build-support/desktop.py#L161-L198)把驱动放入独立的项目镜像，使用系统扩展目录。那块板的镜像和引导程序不能直接套用到 yudi。

[新版补丁](../turnipmetal/local-compiler.patch)由系统编译服务负责 AIR 特化，在自有驱动进程中调用同包的 Adreno 编译器。编译键和缓存与原版分开。接口参考 SnapMetal 的 8fe64cb8599dcb37e6d922eb9204477d60a7c719，具体文件及来源见补丁头。编译成功不能代替实机验收。

在 26B123 的实机上，调整插件后进入绘图提交，随后 A730 指令处理器拒绝 0x70d90001。[计时补丁](../turnipmetal/a730-packets.patch)与锁定版 Mesa 的 A7XX 序列一致。结束采样先等待空闲，再读取 A7XX 计数器。不能发出 A8XX 专用的 CP_BARRIER。保留公共 Mesa 的其他芯片分支。整包搜索字节序列不能验证实际发出的指令。

即使首帧回执显示通过，也要读屏核对。曾有一次接收了同步帧，屏幕与三份共享源都出现竖纹。1280×800 的单平面 `&BGA` 以 5120 字节为一行，XnuDisplay 会按原始平面偏移和行距读取 BGRA。驱动却曾在前 28672 字节写入分块压缩标志，三份样本都含 16000 个非零标志，与每块 16×4 像素的数量一致。[布局补丁](../turnipmetal/linear-scanout.patch)让使用该格式的单平面四字节像素走线性布局。其他格式和私有图像保留各自布局。

### 已呈现桌面后的控制台故障

线性布局版 `kit-f7325181c9f4085c` 已从工作盘进入 1280×800 桌面，面板和共享源画面正常，计算器能交互。Safari 负载 150 运行到 114.53 秒时记录 1920 帧，其中 WebGL 618 帧，错误数为 0。首次播放启动后监测到 scanout_incomplete，随后宿主内核异常重启。没有取得 x420 帧回执，未确定这两个现象存在因果关系。该包已停用作测试候选。

旧宿主模块 f08361cf 的 `xnu_hook+0x12e0` 命中数组越界检查，控制台写入共享日志行时索引已达 1000。原生[宿主补丁](../host/xnu-ko.patch)仅为收集和快照加锁，保留每行 999 字节分段。过滤和输出在释放锁后执行。不同 CPU 完成的独立行可能先后到达，关联回执时核对启动、会话和标记。用[定点测试](../../../tests/test_gpu_console.py)验证实际合并的代码。`kit-f21447e39a30bda6` 替换宿主模块为 7652618e，保留原有驱动、KC、缓存和显卡模块。判断恢复需单独核对实机和正常卸载结果。

### 原生桌面与画面比对

`kit-27517be01ebde929` 在复制共享画面前后核对 GPU 写入状态。写入尚未完成或复制期间发生变化时，显示驱动推迟发布并重试。启动时，GPU 预热等待会让出 CPU，宿主在收到真实请求后才发送应答通知。

本次 Safari 负载 150 持续 240.06 秒，含双窗口缩放、最小化和恢复。页面记录 3,083 帧，其中 WebGL 1,965 帧，页面错误为零，最长间隔 1,901 毫秒。从打开页面到收到完成回执，显示桥记录 4,300 个共享单拷贝新帧，未再触发画面比对拒绝。

首次播放时 Safari 遮挡了播放器。用系统 `open -n` 把播放器带到前台后，22 秒的 3840×2160 Main10 片段输出 528 帧 x420 IOSurface，两次面板采样均显示视频且画面有变化。片尾回到静止桌面时，采集器仍处于 active，触发一次 `presentation_stalled`。重新采集时，窗口能放大和恢复，WindowServer 进程未变。后续测试应核对前台窗口与屏幕画面，确认所有动态负载结束后及时切到 idle。此旧包未验证锁屏和解锁后的组合负载。后续 `kit-402d47011376315b` 在同次启动中完成了[组合验收](../../../docs/REC-TRACKPAD.md#组合验收)。

## 独立核对运行文件

[共享文件构建和装配](../../reproduce/host/README.md#独立装配-rec-数据)只使用本轮输出、源码和固定上游输入。[数据装配器](shared.py)分开核对 55 项共享文件和 [19 项原生组件](../../../manifests/native-components.json)。[共享清单](shared-lock.json)中 53 项固定，另两项为恢复镜像输入清单和显式指定的工作盘路径。该入口不打开旧 REC 归档或目标磁盘，也不生成启动器。回执始终标明 `bootable=false`。

## 独立生成信任缓存

[原厂输入工具](apple-stock.py)只请求 Apple 26B123 恢复镜像中一个压缩成员的 398,225 字节，校验精确范围、解压长度、成员 SHA-384 和原厂内容 SHA-256。已有同一原厂成员时只做本地校验。离线环境可直接指定从同版 IPSW 取得的 `Firmware/141-12228-170.dmg.aea.trustcache`。保留原始容器，勿使用已打包的 `trustcache.bin`。

下列命令从主仓根目录运行。`BUILD` 指向按下节生成的本轮图形构建目录。首次准备原厂文件时使用第一条 Python 命令，之后的打包步骤都在本地运行。

~~~bash
G=tools/gpu-native
APPLE_MEMBER="$BUILD/apple/141-12228-170.dmg.aea.trustcache"
python3.11 -IB "$G/launch/apple-stock.py" "$APPLE_MEMBER"
python3.11 -IB "$G/launch/package.py" --driver-only --apple-member "$APPLE_MEMBER" \
    "$BUILD/metal/out" "$BUILD/metal.tgz" "$BUILD/driver"
~~~

`--driver-only` 使用整包相同的校验和生成逻辑，输出 `firmware/` 与 `guest/`，不读 REC 归档或设备，也不生成启动器。整包构建无需先运行这个选项。原厂的 18,480 条记录全部保留。当前配套仅含两条额外记录，分别属于 [锁定的图形组件](metal-lock.json) TurnipMetal 和 libAdrenoCompiler.dylib。2026-12-31 已离线核实 18,482 条的结果。旧运行包额外继承的 XnuCpuMetal 条目已移除。工作盘副本的早期验证使用 18,483 条的旧缓存。本次新环境使用 18,482 条，实机 WindowServer 已加载主驱动与编译插件。

## 离线复现

默认按[开发基线](../../../manifests/native-components.json)核对 19 项组件。开发版内核 `86427bc2` 保持不变。以全量构建 `f563d9f2` 的输入为基础，更新 XnuInput 和 XnuDisplay 并重链 KC `a7765cd0`，与带[原生指针](../../boot-menu/trackpad/cursor-plane.h)的显示程序 `805cb6d1` 配套。XnuInput 启用 `YUDI_REC_PEN=1`，XnuEthernet 使用原生无线访客源码。重建后按本轮 `kc/verify.json` 核对内核和 KC 的摘要。首次安装和日常桌面共用同一份输入。不要混入平板文件、旧 REC 归档或其他版本的中间文件。[原配套清单](../../../manifests/native-paired.json)只用于核对历史配套。

从源码根目录执行。按[宿主构建](../../reproduce/host/README.md#独立装配-rec-数据)准备 `SHARED`（55 项共享文件所在目录）、`HOST`、`MODULES` 和 `WIFI`。蓝牙与显卡探针直接取自 `HOST`。输出写入新的私有目录。

- 使用 Python 3.11、bubblewrap、LLVM 21.1.8、ld64 956.6、glslang 16.7.0、rcodesign 0.29.0 和 MacOSX26.1.sdk。把 SDK、交叉链接器前缀、签名工具文件及 glslang 可执行目录分别设为 `SDK`、`PREFIX`、`SIGN` 和 `GLSLANG`。工具链路径和 SDK 摘要检查见 [metal-local.sh](../build/metal-local.sh)。
- `TURNIPMETAL` 指向固定的干净检出。输入目录 `INPUTS` 需提供 `git/verified` 下的 Mesa Git 仓库，以及 LLVM 21.1.8 的 `llvm`、`cmake`、`third-party` 三份源码压缩包。提交和输入摘要取自 TurnipMetal 固定版本的 pins 及本项目 [驱动回执](metal-lock.json)。构建在不联网的编译环境中进行。
- `DVM` 指向本轮 [macOS-DroidVM](https://github.com/Droid-VM/macOS-DroidVM) k27 构建树，含 26B123 原厂 KC、按现行签名策略编译的内核对象、编译记录和链接文件列表。实测 `configs/env.lock.json` 的 SHA-256 为 `9b3ad57fc0dd5c521b2794b0a18372188b827f714dff03c698521534b91722e8`，`scripts/build-native-kext.py` 为 `a3c64c0a7a19027c5963ad9a2b1394f3d2e35ebfdee68bd11483086c7e5519f3`。从 0034 起先在干净源码上应用全套补丁（含 0032、0033、0034、FKI 内存和宿主事件），在新对象目录以 `JOBS=12 XNU_VIRTUAL_TIMER_ONLY=1` 完整编译 k27。用 `kc27-layout.py` 按新内核重算段地址后再次链接，再用同轮编译记录构建十驱动。只有配置相同的后续增量修改才使用 `relink-k27.py`。
- `OBJECTS` 为本轮驱动输出根目录，默认在构建树的 `out/x12377/native-kexts`。每项传入该驱动的 `objects.json`，内容为本轮目标文件的绝对路径。分目录构建时按下方顺序分别指定实际路径。不要把本机绝对路径写回仓库。[装配器](../build/native-kc.py)从仓内定义生成十份链接清单，核对对象顺序，补入显示依赖及 26B123 无线接口描述。
- GPU 驱动源码由 [stage.py](../guest/stage.py) 准备，显示驱动需 `YUDI_NATIVE_SCANOUT=1`。原生无线使用[访客源码生成器](../../boot-menu/wifi/native/stage.py)的 `guest` 结果，含无线控制器、扫描、站点和以太网对象。八驱动托管实验构建不能作为这里的 KC 输入。

- `DISK_IMAGE` 是只读检查用的已准备系统盘。向平板的独立私有目录传输副本，核对整盘摘要后取得 `WORK_DISK` 和 `INODE`。工作盘路径、inode、字节数、卷标识以及运行内核与 Boot 摘要都会进入探针。换盘后重新生成运行包。
- 在 Linux 上以 `tar --owner=0 --group=0` 打包，平板在新建的 root 私有目录内使用 `tar -xzof` 解包。先核对整包摘要，再核对设备属主、文件清单、配套固件和实际工作盘。未验证前不得覆盖当前入口。

```bash
G=tools/gpu-native
bash "$G/build/metal-local.sh" "$BUILD" "$TURNIPMETAL" "$INPUTS"
python3.11 -IB "$G/tests/linear-scanout.py" "$BUILD/metal/TurnipMetal"
KERNEL="$DVM/out/k27/kernel-k27.macho"  # 本轮全量编译并按新地址链接的内核
python3.11 -IB "$G/build/native-kc.py" "$DVM" "$KERNEL" "$BUILD/kc" \
    "$OBJECTS"/{XnuCPU,XnuDisk,YudiGpu,XnuDisplay,XnuEAN,XnuInput,XnuEthernet,XnuShm,XnuBluetooth,XnuUsb}/objects.json
python3.11 -IB "$G/launch/shared.py" --shared "$SHARED" --host "$HOST" --modules "$MODULES" \
    --wifi "$WIFI" --firmware "$BUILD/kc" --work-disk "$WORK_DISK" --output "$BUILD/data"
python3.11 -IB "$G/launch/package.py" --apple-member "$APPLE_MEMBER" \
    --disk-image "$DISK_IMAGE" --work-disk "$WORK_DISK" --inode "$INODE" \
    "$SHARED" "$BUILD/data/files" "$BUILD/metal/out" "$BUILD/metal.tgz" "$SLOT"
# 仅在升级已安装驱动时生成迁移包
# python3.11 -IB "$G/launch/migration.py" "$BUILD/metal.tgz" "$PREVIOUS_METAL_SHA256" "$BUILD/migration.tar"
bash "$G/build/diagnostics.sh" "$DIAG"
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags='-s -w' -o "$BUILD/deliver" "$G/launch/deliver.go"
```

传送工具也已使用 OrangeFox 16 源码所带的 Linux Go 1.23.4 从空缓存构建。系统 PATH 没有 Go 时，将上面传送工具行中的 `go` 改为 `"$FOX16/prebuilts/go/linux-x86/bin/go"` 即可。宿主蓝牙仍使用其锁定工具链。

用短命令 `bash tools/gpu-native/build/metal.sh "$SDK" "$WORK"` 时使用同一套工具和补丁。预先将源码和已校验的依赖放在 `$WORK/TurnipMetal` 与 `$WORK/inputs`。输出目录 `$WORK/release` 必须尚不存在。

脚本按顺序应用 a730.patch、local-compiler.patch、a730-packets.patch 和 linear-scanout.patch。常规复现用上面的全量命令。已有早期基础构建（原 libadreno.a 的 SHA-256 前缀 8f1ee927）时，第四个参数可指定该构建根目录。此时脚本核对归档、编译器、头文件与编译命令，按新补丁重编 record.cc 并重新链接前端。原目录保持不变。当基础库已包含 7e40c08b 的 A730 修正时，直接复用该库，仍检查对应补丁。增量方式不生成上游测试程序。修改源码产生不同摘要时，默认不予打包。用 YUDI_METAL_CANDIDATE=1 可以单独产出供审核的候选文件，package.py 仍核对整个锁文件。

[迁移器](migration.py) 使用当前运行包配套的主驱动摘要和归档。PREVIOUS_METAL_SHA256 是原有 TurnipMetal 可执行文件的摘要，首次安装用 absent。先核实当前进程未加载要更新的插件。在访客中将迁移包传到 root 私有的 `/private/var/tmp/yudi-metal.XXXXXXXX` 临时目录，独立核对外层摘要后再解包并在该目录运行 `/bin/sh ./apply.sh`。脚本仅支持同一编译器库的升级，会保留原插件，并在安装后校验失败时尝试恢复。记录输出的 METAL_INSTALLED 和 METAL_SAVED 并复核实际加载。

[deliver.go](deliver.go) 只在本机共享套接字空闲时传输一份与摘要相符的归档。中途失败时不要覆盖已有服务。接收端需独立校验归档和安装后的签名。安装文件的签名检查无法证明编译进程能使用插件。

## 更新现有直显桌面的编译缓存

`metal-local.sh` 默认编入 [StageCache](../turnipmetal/cache/StageCache.h)，锁定补丁、头文件、驱动和完整归档。保留进程内缓存。普通用户进程可以在同一用户、同一可执行路径和相同编译身份下复用磁盘结果。沙盒拒绝写入、读取失败或条目损坏时继续本地编译。日志 `YUDI_STAGE_CACHE` 在计数到达 2 的幂时采样，按进程分别记录 ram、disk、builds、writes 和 compile_us。验证时先退出设置并确认旧扩展退出，再比较同一面板新 PID 的 disk 和 builds。不要用同一进程的二次打开代替跨进程验证。

已安装旧驱动的直显桌面可用下列离线命令生成更新包。BASE 是保留完好的旧版 kit 目录。GPU ABI、芯片和编译器必须相同，输出目录须不存在。

~~~sh
python3.11 -IB "$G/launch/refresh-metal.py" "$BASE" "$BUILD/metal/out" \
    "$BUILD/metal.tgz" "$APPLE_MEMBER" "$BUILD/refresh"
~~~

`install` 和 `restore` 是新旧只读载荷的单用户维护包，`desktop` 是正式桌面包。按下节挂载数据卷后，在维护环境用独立 shell 执行生成的 `install.sh`。仅在进程表有效、未运行 WindowServer、旧版摘要匹配时更新。核实 `YUDI_METAL_RESULT 0`，保留 `METAL_SAVED` 所指的原件和原运行包。单用户模式没有桌面帧，须查 APFS 卸载和访客停机记录。正常停机后切换桌面，核对加载路径、摘要和渲染验收。回退时先在单用户环境恢复原驱动并验签，再切回原桌面包。工具本身不写设备。

## 新盘首次安装

先核对副本的系统版本为 26B123，Preboot 中的 OS 与 App 已展开，访客控制台可用。只对没有旧驱动的独立测试盘使用以下命令，输出在电脑端。

```bash
rev=$(sed -n 's/^revision=//p' "$SLOT/active.conf")
python3.11 -IB "$G/launch/first-install.py" "$BUILD/metal.tgz" \
    "$SLOT/releases/$rev/guest/yudi-payload.img" "$BUILD/install-first.sh"
```

检查橙狐当前会话、运行包、工作盘、只读 hostdisk 和控制台路径一致后，通过下节带应答的控制台发送经过摘要核对的脚本。只读 `/dev/rmd0` 以 4096 字节读取，去除填充后复核归档。安装器在新目录中校验主程序、编译插件及签名，已有插件时停止。保留 `METAL_INSTALLED` 和 `YUDI_METAL_RESULT 0`，在正常启动后核实实际加载及出帧。出现失败时按回执查对应阶段。

**首次安装与正常启动分开判定。** 本轮新盘通过 `dd` 读取 1,239 个块，填充后 5,074,944 字节，实际归档 5,071,756 字节。首次启动的 WindowServer 早于驱动安装，进程崩溃报告显示 Metal 合成检查触发 SIGABRT，已加载映像里没有这两个文件。接替进程加载了两者并显示桌面。保留首次退出记录，即使后来能看到画面，也要正常关停访客，从装好驱动的同一工作盘冷启动，核对新会话的 `presented`、实际加载和面板。已有驱动时不要重复安装。

### 从 66 层盘首次启动

实测 26B123 可用 [Preboot 已展开的新盘](../../../docs/BUILD-IMAGE.md) 启动到单用户终端。保留正常打包命令生成的桌面包。同一批次再生成独立的安装包，两者使用相同的工作盘、KC、信任缓存和驱动。只有新盘初装或离线修复才选安装包。普通启动沿用桌面包。

```bash
python3.11 -IB "$G/launch/package.py" --install-mode --apple-member "$APPLE_MEMBER" \
    --disk-image "$DISK_IMAGE" --work-disk "$WORK_DISK" --inode "$INODE" \
    "$SHARED" "$BUILD/data/files" "$BUILD/metal/out" "$BUILD/metal.tgz" "$BUILD/first-boot"
```

1. 核实独立工作盘与安装包配套，正常关停原访客，再选择安装包。确认本轮启动日志出现 `single user` 为 `0x1`、`dyld cache mapped system-wide`、`-sh-3.2#`。用唯一标记验证命令应答。单用户阶段没有桌面帧。
2. 在访客终端中查看 `/sbin/mount`。若 Data 未挂载，依次执行 `/sbin/mount -P 1`、`/usr/libexec/init_data_protection`、`/sbin/mount -P 2`。执行 `/sbin/mount -uw /System/Volumes/Data`，确认 Data 属于当前根卷组并已可写，`/private/var/tmp` 与 `/Library/GPUBundles` 可用。26B123 可能提示无 SEP，以实际挂载结果为准。
3. 按上文执行生成的 `install-first.sh`。有 `YUDI_METAL_RESULT 0` 后不要再次安装。这个阶段才会从 `/dev/rmd0` 读取驱动。
4. 在这台 yudi 的全新 26B123 访客中还需两项准备。用同一带应答的控制台把[硬件看门狗适配](prepare-watchdog.sh)和[关机与桌面状态服务](install-rec-power.sh)分别交给访客的 `/bin/sh` 执行，使用独立的任务名，核实回执。已有相应配置时跳过。只在独立工作盘使用，不能对宿主或原始恢复盘执行。
5. 正常关机。核对本轮 `YUDI_GUEST_HALTED`、加载器退出和模块释放。现有 REC 桌面判定会将未出帧的安装会话记作 `incomplete-session`，不能只靠这个字段判断安装或关机结果。换回同盘桌面包，冷启动后核对 `status=presented`、真实面板和 Finder。等 `YUDI_REC_POWER_READY` 后可通过当前会话专属控制台发送一行 `YUDI_DESKTOP_CHECK`，等到 `YUDI_DESKTOP_DONE` 再读取进程和驱动加载结果。首启可退出键盘设置助理。

新盘第一次普通启动送出了 19 帧，随后 `watchdogd` 连续退出，XNU 明确记录 `watchdogd[347] exited` 和 panic。该服务设置了 `PanicOnConsecutiveCrash`。上面的适配只对该访客的启动配置增加 `com.apple.watchdogd` 禁用项，保留已有配置。恢复时在单用户模式仅撤回本次新增的键。新服务只识别状态查询和[已有的关机请求](yudi-stop.sh)，不提供交互式 shell。需要下节的通用访客诊断时，另行核对是否具备对应的控制台支持。

## 启动和收尾

原生运行包目录为 `/data/adb/yudi-native`。只有在原会话已正常停止、模块均已释放且 stock.sha256 全部匹配时，才可切换本次启动的临时菜单。[activate.sh](activate.sh) 的 enable 和 disable 使用临时挂载，切换后仍需通过橙狐的独立启动页面交接显示和输入。不会写入恢复镜像。回到旧菜单前先核对工作盘已卸载并保留失败回执。

1. 先核对当前回执、设备启动编号、模块、服务进程和运行路径。本次启动专属的日志以工作盘状态目录的 `visible-ab/zero-diag-recovery-<session>` 为前缀。捕获程序在插入 XNU 前必须收到内核标记。
2. 显卡模块装入后，服务打开 KGSL 并等待 XNU 注册。在 `yudi_gpu_start` 之前打开通道会返回 ENODEV。服务限时等待，遇到 EBUSY、EPERM 或错误路径立即失败。注册成功才检查两个设备描述符、桥接与硬件型号。
   进程打开两个文件描述符只能证明通道存在。显示桥再次打开 KGSL 时，可能阻塞访客的第一笔计时任务。启动器从本轮内核采集标记之后检查准确的芯片编号和非零可用容量。只有访客已通过计时与缓存一致性自检，才记录 `guest_gpu_ready` 并启动显示桥。两个时刻都应早于第一帧。

3. 还需确认访客识别显卡、桌面进程实际加载对应 bundle、共享新帧单次拷贝、同步信号和显示翻转。黑屏、进程退出或挂起时先停载和保全，不能把持续重复的面板翻转当作桌面首帧。
4. REC 中使用随包构建的诊断脚本。将 `YUDI_GPU_DIAG_CONSOLE` 指向当前 XNU 的 console_in，`YUDI_GPU_DIAG_SESSION_DIR` 指向配套 visible-ab，`YUDI_GPU_DIAG_READER` 指向该诊断目录的 source-reader，并导出 `YUDI_GPU_DIAG_REC=1`。采集结果仍保存在原 first-fault 目录。仅旧版串口命令环境支持逐行传输。仅接受桌面查询和关机的系统须在已登录的终端按[手动采集流程](../../guest-tests/accept/README.md#受限串口)启动日志。两个 2880×1800 RGBX 缓冲均保留填充及前后翻转日志。没有可关联的共享 serial 时不能判定哪一帧真正上屏。
5. 通过桌面核验后按[设备验收](../../../docs/DEVICE-20261212.md)完成组合负载。正常退出需有同轮 APFS 卸载、访客停止、加载器退出和模块释放证据。没有成功呈现时即使停机正常也应保留失败状态。重新启动同一版本验证后，才可退役旧运行包。

## 启动后退出橙狐

macOS 的画面确认显示后，橙狐的界面、文件传输等子进程和解锁服务退出，内存交还 Linux。安卓数据保持解锁，共享文件夹照常可用。

| `/data/adb/yudi-tools/solo` | 行为 |
| --- | --- |
| 没有此文件 | 恢复镜像带有系统选择页时启用，原镜像不启用 |
| `on` | 启用，原镜像也可以 |
| `off` | 不启用，关机后返回橙狐 |

- macOS 正常关机后重启平板。异常结束时重新启动解锁服务和橙狐。
- 启动器先脱离橙狐的进程组和控制组。若同名进程有多个，须由 init 确认主进程并核对其余进程的分组。仅迁移身份和独立会话均匹配的既有无线服务。仍有会话进程留在其中时，放弃退出并输出 `YUDI_SOLO_HELD`。
- 橙狐退出后的输出写入本次会话的 `*.solo.log`。`YUDI_SOLO_READY before_kb= after_kb=` 为退出前后的 `MemAvailable`，差值是宿主可用内存的净变化，受同期活动影响。macOS 的独占池大小不变。
- `qseecomd` 保留，安全环境在其他时候也会调用它。

带选择页的恢复镜像自动转到当前选中的运行包，不需要每次启动后运行 `rec/activate.sh`。该镜像由设备树仓库的 `macos/choice/repack.py` 生成，内核须用同一镜像生成指纹，否则不会预留内存。当前[精简宿主](../../boot-menu/memory/exclusive/README.md#精简宿主更大的池)使用 `patches/rec-exclusive/build.sh 输出目录 12608+ recovery.img`，固定容量回退版使用 `12608`。

**选择页实测。** 2026-12-31 在 16 GiB 平板 A 槽读回 `recovery_a 55739d3c`、`boot_a 6d102e83`，运行内核 build ID 为 `b01e43db835cf063af682468e01fb64e52f4f17e`。解锁后自动显示 macOS、安卓（重启）、橙狐。通过橙狐触摸接口点击 macOS，未绑定临时菜单，`solo` 文件不存在。启动包 `kit-251d6ab3363b6f83` 核验通过，`FKI owned` 和 `span` 均为 `0x314000000`，即 12,608 MiB。收到 `YUDI_SOLO_ARMED`、`presented`、`YUDI_SOLO_READY`。宿主可用内存从 1,506,232 KiB 增至 1,764,260 KiB，净增 251.98 MiB。USB 转为 ADB 后自动重连，橙狐服务停止。访客 26B123 的 WindowServer、Finder、Dock 均运行，面板显示锁屏，输入测试密码后可见桌面和 Dock。未测试另外两个按钮及异常恢复。

**原版菜单实测。** `kit-08190b08148d39ef` 在原菜单手动开启后输出 `YUDI_SOLO_ARMED`，4 个无线服务已移出橙狐控制组。退出前两个橙狐进程合计 PSS 约 235.6 MiB，三个解锁服务约 4.7 MiB。终止这些进程后，`YUDI_SOLO_READY` 报告宿主可用内存从 1,473,628 KiB 增至 1,764,504 KiB，净增 284.06 MiB。独立采样在停止后约 7.5 秒仍为 1,764,896 KiB。用户确认断线后平板已进入 macOS 桌面。随后收到正常关机、清理成功和自动重启回执。不要将 PSS 当作净释放量。

**USB 调试。** 文件传输和 ADB 共用一个复合设备。在 `kit-08190b08148d39ef` 上，橙狐停止后 init 仍尝试绑定 `mtp,adb`，USB 控制器报 `failed to start g1: -19`，写入 UDC 返回 `No such device`。没有观察到 adbd 进程退出的记录。`kit-489c088ee3f41447` 在原有 `mtp,adb` 设备模式下采样完成后，经 `none` 切回 `adb`。`YUDI_SOLO_ADB_BOUND` 表示控制器已绑定，电脑端还须确认设备重连。

**ADB 重连实测。** 橙狐停止后，旧组合短暂报一次 `-19`，随后 init 重新启动 adbd。电脑两次成功命令之间相隔约 1.9 秒，原 shell 中断，USB 自动重连。重连后约 62 秒内 165 次查询全部成功，橙狐仍为 `stopped`。跨越切换的采集须重建 ADB 连接。访客进入桌面后出现解锁页，前后控制台 UID 和 WindowServer、Finder、Dock、loginwindow 的 PID 均未变化。

**自动登录后再次锁屏。** 上一轮空闲约 20 分钟后，`loginwindow` 记录屏保触发锁屏（`kLWLockFromScreenSaverIdleLaunch`，原因 3），并保存自动登录用户的锁定状态。本轮 `lockScreenIfNeeded` 在启动桌面时读到 `screenWasLocked`，按 `kLWLockFromCookieFile`（原因 7）请求立即锁屏。解锁界面出现约 30 秒后才记录关屏。实测接入交流电，`pmset` 的 `sleep` 和 `displaysleep` 均为 0。解锁后系统记录了清除锁定标记的操作。
