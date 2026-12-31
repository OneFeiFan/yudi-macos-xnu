# FKI 访客分段内存实验

本页记录分段内存与借页实验。当前 FKI 使用[独占预留](../tools/boot-menu/memory/exclusive/README.md#独占构建的变更)，已移除借页服务。

目标是在 Android 正常管理物理内存的前提下启动 macOS，取消启动前一次性拿到数 GiB 连续物理内存的要求。此功能默认关闭，仅供离线构建。现有启动器、常规安装包和设备配置保持原样。

## 源码在哪里

| 组件 | 维护位置 | 责任 |
| --- | --- | --- |
| Android 5.10.272 内核 | [独立内核仓的固定提交](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tree/82bdfaa2874b02ff07b61e857a7db7f73cc58c2d/source) | 提供 FKI、CMA 和 Linux 连续页分配。复用现有内核接口。 |
| Android 上加载的 `xnu.ko` | [分段分配器](../source/xnulinux/xnu-ko/fki_extents.h) 和 [宿主补丁](../source/xnulinux/fki-memory/xnu-ko.patch) | 申请、验证、记录、释放内存，校验 GPU 导入的实际页组。 |
| macOS 访客内核 | [k27 基础补丁](../source/xnulinux/xnu-patches) 加 [分段补丁](../source/xnulinux/fki-memory/0001-linux64-exclude-unowned-ranges.patch) 和 [页表补丁](../source/xnulinux/fki-memory/0002-linux64-host-pages-in-holes.patch) | 在页表、启动分配器和空闲页统计中排除不属于访客的范围。 |

项目主仓保留可重放的变更。完整 Android 源码及其版本由内核仓管理，完整 XNU 源码由 [K27 构建流程](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/workflows/hosted-kernel.yml) 准备。

## 计算内存预算

先选出能容纳启动镜像、设备树及早期页表的连续区。每次向现有 `fki_contig_alloc` 请求至多 512 MiB。遇到 `ENOMEM` 则逐级减半，最小 64 MiB，最多接受 64 段。按物理地址排序后，最低地址的那一段必须放得下启动数据和 `max(64 MiB, 物理跨度 / 64)`。跨度上限是 16 GiB。首段不足、范围异常或地址窗口不够都会停止启动。

* `ram_mb` 限制启动数据之外可申请的上限。加上启动数据后向下取整到 64 MiB。`ram_min_mb` 指定同一口径的最低要求。两者之间应留有取整和碎片余量。
* `host_guard_mb` 是给 Android 和 GPU 留的空闲页余量，实验要求显式指定且至少 512 MiB。这是输入下限，不能据此推断任何设备只需保留 512 MiB。每段申请前后读取 Linux 当前空闲页数。并发分配可能改变该数值。它不能保证后续 GPU 一定有足够的内存。
* 要求 B13、`mode=3`、`vm16k=1`，以及没有 `mem=8G` 限制、固定 `fki.carve_*` 或 `fki.reserve_mb` 预留的专用测试环境。固定预留区的句柄会被拒绝。不要把 [16 GB 固定配置](DUAL-BOOT-STUDY.md) 用到 8 GB 和 12 GB 设备上。

加载器把跨度写入 `memSize`，把分配总量写入 `memSizeActual`，在 `/chosen/darwinboot-memory-excluded` 写入段间空洞。KC 内的 `_linux64_fki_holes_v1` 必须具有预期初值。装载后写入空洞总字节数及最低位标记。访客同时核对标记、数量、范围、对齐、排序和总量。XNU 保持页号与元数据的线性对应，空洞页不会进入可分配队列。每次借用 IOSurface 时，内核先固定页组列表，再核对每个 16 KiB 页组是否完整落在某一段内。DMA-BUF 持有模块引用，最后一个借用释放后才允许卸载。

在分段构建中，启动时按 2 MiB 粒度记录空洞。最多 16 GiB 地址跨度只需 1024 字节位图和 8 字节基址。底层 `pa_valid()` 与启动遍历共用这张表，避免把位于空洞内的宿主 GPU 页计入 XNU。旧分段 KC 与新分段 KC 共用交接标记，不能凭标记判定已包含第二份补丁。实机验证前需要按当前源码重建，并按输出摘要识别版本。

## 复现离线检查

在 Linux 主机安装 Python 3、PyYAML（Debian 上为 `python3-yaml`）、Git、GNU patch、GCC 和对应的 ASan、UBSan 运行库。从本仓根目录执行以下命令。

```sh
python3 -B tests/test_fki_extents.py
```

测试编译与模块共用的 C 分配器及补丁中的 XNU 起始范围解析代码。用模拟器替代 FKI 分配接口和设备树读取。逐个 16 KiB 页组比较双方结论，并在第 1 到第 20 个请求分别注入失败。以下数字只用于复现测试，未在对应容量的设备上启动。

| 模拟容量 | 成功分配总量，含模拟启动区 | 段数 | 空洞数 |
| --- | ---: | ---: | ---: |
| 8 GiB | 4096 MiB | 8 | 7 |
| 12 GiB | 7168 MiB | 14 | 13 |
| 16 GiB | 10240 MiB | 20 | 19 |

另测了相邻块、错位和重叠、固定区句柄、过大的跨度、最小启动区不足、无效交接数据及回收。模拟 GPU 在申请中途取走 4096 MiB 时，分配器在保留 1024 MiB 余量后停在 3072 MiB。若余量已经跌破设定值，则撤销本次申请。

## 构建一对实验产物

沿用[外部模块流程](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/scripts/fki-modules.sh)准备匹配的 ACK 编译器和有完整 `Module.symvers` 的 5.10.272 FKI 内核输出。另按[访客流程](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/scripts/hosted-kernel.sh)准备独立的 DVM 工作目录及匹配的原厂 KC。设置 `ACK_BIN`、`KERNEL_OUT` 和 `DVM_ROOT` 为绝对路径。不要复制旧的 XNU 对象目录，编译记录可能持有原目录的绝对路径。

```sh
export YUDI_FKI_EXTENTS=1 YUDI_GRAPHICS=b13
bash tools/build-kmods.sh "$KERNEL_OUT" out/experimental-fki
YUDI_KC_BUILD_ONLY=1 DVM_ROOT="$DVM_ROOT" bash source/xnulinux/scripts/vm-xnu-rebuild.sh
unset YUDI_FKI_EXTENTS YUDI_GRAPHICS
```

模块输出在 `out/experimental-fki/`。访客输出在 `$DVM_ROOT/out/k27/kc-k27.bin`。扩展模块还需 `si_meminfo` 和 `kmemdup` 两个现有导出。对应的[附加 CRC](../.github/abi/yudi-5.10.272-extents.symvers)只用于实验构建。常规构建请从独立的干净 DVM 源码目录开始。测试版 KC 和常规模块不能混用。默认 Actions 没有开启实验开关。只有模块和访客同时启用后，安装包生成器才会使用实验配置。[CPU 与渲染分工](DUAL-BOOT-STUDY.md#cpu-与渲染分工)独立于内存大小。

## 从 Actions 构建配套实验包

在包含这些改动的分支手动运行 **Build yudi installation kit**。选择 `graphics=b13`。一次运行同时生成宿主、访客 KC 组装材料和配套模块。常规推送沿用固定输入。

| `memory_profile` | 模块与访客 | 宿主 | 下载的 artifact |
| --- | --- | --- | --- |
| `contiguous`（默认） | 原连续内存 | 常规版 | `yudi-install-kit` |
| `fki-extents-v1` | 分段分配 | 常规 B13 | `yudi-install-kit-fki-extents-v1` |
| `fki-loans-v1` | 分段分配和借页 | B13 加借页及提交回执 | `yudi-install-kit-fki-loans-v1` |

选择 `legacy` 时只支持默认配置。实验包不会生成常规升级资产。它们沿用 B13 桌面，不包含[直连 Turnip 实验](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/gpu-b13/direct/README.md)。可用以下命令下载指定分支的成功构建，也可追加 `--run 编号` 锁定某次构建。下载工具核对摘要、版本、图形栈和内存配置。

```sh
python3 -B tools/get-yudi-kit.py --branch codex/gpu-b13-source \
  --graphics b13 --memory-profile fki-loans-v1 --output out/loans-kit
python3 -B out/loans-kit/prepare.py --check
```

以上操作需要该分支已上传并完成新工作流。本轮只做本地离线验证。安装包不包含 Android 启动镜像，不能拿有 `mem=8G` 或固定预留的旧版启动配置直接启动实验包。不要为此格式化 `/data` 或改动原盘。

## 实验启动器

[构建脚本](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/scripts/pack-kernel.py)在实验版 `kernel.json` 中写入所选的 `memory_profile`。组装 KC 时会检查配套符号的数量、地址对齐和初值。打包时同时检查 B13、固件及模块摘要、内核标记与模块参数。缺少配套信息或出现混版时停止。不要手改清单切换版本。

常规配置仍使用桌面 6000 MiB、安装和恢复 4200 MiB。分段配置共用一份[预算脚本](../tools/device-launch/fki-budget.sh)，不清缓存、不上线 CPU、不修改启动镜像。

* 电脑安装器在传盘前读取活动内核参数。若有 Linux 内存上限、固定预留或关键参数不可读，停止。准备升级时可能有旧访客运行，此时只检查配置，不提前扣除旧访客的占用。状态和回退操作保留原入口。
* 绑定后的 `sh "$release/start.sh" --check` 只检查完整性。加一个 `desktop`、`install` 或 `restore` 参数可只读检查对应预算。启动桌面或安装访客时，在准备服务前检查一次，进入 `boot-probe.sh` 后重新计算。加载器仍逐段检查实际余量。
* 保留 `cpus=4 cpu_first=4`。FKI 用在线 CPU 总数限制核数，又用物理编号读取各核标识。分段启动前从 `/proc/stat` 确认 CPU 0–7 在线，缺核则输出掩码并退出。这个快照无法防止后续热插拔。

预算使用 `/proc/meminfo` 的 `MemTotal` 和 `MemFree`，与分配器口径一致。下列数值是实验初值，未在平板上标定。

* 为 Android 和 GPU 留出可见总量的八分之一，按 64 MiB 向上取整，至少 1024 MiB。这个余量只用于计算上限，不会提前占用内存。
* 从空闲内存中扣除余量和最大启动区 512 MiB，向下取整至 64 MiB，限制在 15872 MiB 以内。当结果刚好等于访客下限时，从上述 512 MiB 中留出 64 MiB 给分配器取整。首段最大 512 MiB，启动元数据至少要占 64 MiB，可成功装入的启动数据最多 448 MiB。空闲量门槛不变。启动日志中的 `FKI_BUDGET` 表示上限，实际分配量以模块输出的 `FKI owned` 为准。
* 桌面模式暂用 3072 MiB 下限，安装和恢复模式用 2048 MiB。低于下限停止。应用缓存很多时，即使 `MemAvailable` 较大，`MemFree` 仍可能不够。不能据此断定整台设备内存不足。

以下为模拟输入，均假设 Android 已用掉 2048 MiB。

| Linux 可见总量 | 当前空闲 | 宿主余量 | 访客目标上限 |
| ---: | ---: | ---: | ---: |
| 8192 MiB | 6144 MiB | 1024 MiB | 4608 MiB |
| 12288 MiB | 10240 MiB | 1536 MiB | 8192 MiB |
| 16384 MiB | 14336 MiB | 2048 MiB | 11776 MiB |

以下测试只运行电脑上的预算代码和安装包准备工具。可选的实物输入测试需要 `kmod` 和 `binutils`，从指定目录读取三个模块、`kernel-k27.macho` 和 `kc-k27.bin`。其他组件和磁盘标识均为模拟数据，临时包会自动清除。

```sh
python3 -B -m unittest discover -s tests -p test_candidate_binding.py -k budget -k mixed_memory
python3 -B -m unittest discover -s tests -p test_b13_delivery.py -k extents_install_kit
YUDI_FKI_TEST_ARTIFACTS=/path/to/paired-build \
  python3 -B -m unittest discover -s tests -p test_b13_delivery.py -k extents_built_artifacts
```

## 运行时借页实验

`fki-loans-v1` 让 GPU 在需要时使用 XNU 的空闲页，归还后仍由 XNU 管理。FKI 不把这些页交回 Linux 的通用分配器。此配置默认关闭。单独启用 `YUDI_FKI_EXTENTS=1` 只改变启动内存布局。

### 一批页怎样往返

1. [B13 宿主](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/source/xnulinux/fki-memory/fki_render.rs)只为 `xm2v_buffer_new_page_aligned` 中选项为零、长度为 16 KiB 整数倍的缓冲申请借页。一次只借一批，最多 256 页（4 MiB）。第一次缺页时记录需求，当前分配继续走原路径。后续匹配的请求才会取走这批页。普通分配、IOSurface、视频和上屏保持原路径。
2. 下一次 XnuDrm 调用带回需求。[XNU 工作线程](../source/xnulinux/fki-memory/guest-service.h)非阻塞地取空闲页，检查保留水位和等待者，整批清零后经现有 linux64 通道交给宿主。部分失败会全部撤销。等待处理期间约每 32 ms 检查一次。未交给渲染器的批次遇到压力或超过一秒即可撤回，仍有旧映射时先等映射释放。
3. [宿主模块](../source/xnulinux/fki-memory/host-exchange.h)核对序号、页边界、重复地址和其他 DMA 映射，复用 `yudi_dma16` 导出。页表只来自访客内核。宿主渲染器须具备 `CAP_SYS_ADMIN`，并能打开 `/dev/xnufb`。只有 M2V 实际导入 DMA-BUF 且保留原指针才采用该缓冲。导入失败则继续用原分配器。
4. 缓冲存活期间，桥接层在每次提交前登记，包括纹理读回用的内部提交。最多同时跟踪 32 笔。工作线程把每笔完成围栏交给内核，避免阻塞解码线程。无法导出有效的同步文件时，只有受信的配套 M2V 完成等待且状态为 `Completed` 才能报告成功。这条后备路径依赖渲染器正确报告。
5. 控制文件关闭、所有已登记提交完成、DMA-BUF 最后一个引用释放后，XNU 才能按批次清零并归还。确认可重传，旧确认不会释放新批次。借出的页不进入宿主缓存。

### 退出与恢复

* 渲染进程提交了围栏再退出，内核仍持有围栏。全部完成并释放最后一个 DMA 引用后可以重新借页。访客 CPU 全部停止后，宿主延迟工作负责收尾，不再等待已退出的 XNU 回复。
* 提交中途退出导致凭据缺失、围栏失败、登记溢出或主动放弃时，锁定本批，后续分配使用原路径。超时不会触发强制归还。没有可靠的完成证据时，模块引用会阻止卸载，整个 FKI 分配都可能保留到平板重启。勿强制卸载。
* 读取 `/sys/module/xnu/parameters/fki_loan_status` 可查看开关、序号、在借页数、持有者和统计。`grants`、`bytes` 记录已导出的批次和字节，`begins` 记录登记数，`sync_fd`、`completed` 分别记录两种完成凭据，`returned` 记录访客确认归还的批次。`wait_mask` 的 2、4 位值分别表示等待 DMA、GPU。`failed=1` 表示借页已锁定。仅有导出记录不能证明上过 GPU，也不能据此计算内存收益。

### 离线复现

在仓库根目录执行。沿用上面的 ACK 和 DVM 准备步骤。宿主还需要 B13 的 Rust nightly、rust-src 和 ARM64 交叉编译器。下列输出目录应为空，整个过程不加载设备模块。

```sh
python3 -B tests/test_fki_extents.py
python3 -B -m unittest discover -s tests -p test_candidate_binding.py -k paired_loan -k mixed_memory -k budget
(
  set -eu
  export YUDI_GRAPHICS=b13 YUDI_FKI_EXTENTS=1 YUDI_FKI_LOANS=1 YUDI_KC_BUILD_ONLY=1
  bash tools/build-kmods.sh "$KERNEL_OUT" out/loan-modules
  bash source/xnulinux/scripts/vm-xnu-rebuild.sh
  python3 -B tools/gpu-b13/prepare.py --fki-loans out/loan-b13
  probe="$PWD/out/loan-b13/source/xnulinux/gpu/xnu-m2v-remote"
  export YUDI_HOST_TARGET=aarch64-unknown-linux-gnu
  bash "$probe/build-host.sh" "$PWD/out/loan-host"
  python3 -B tools/gpu-b13/prepare.py --check-runtime "$PWD"/out/loan-host/src.*/m2v-vendor-local
  CC=aarch64-linux-gnu-gcc bash "$probe/build-ring-host.sh" "$PWD/out/loan-pair" \
    "$PWD/out/loan-host/target/$YUDI_HOST_TARGET/release"
)
```

单独检查编译可用 `ACK_BIN="$ACK_BIN" python3 -B tools/check_fki_loan.py --k27-out "$DVM_ROOT/out/k27" --kernel-out "$KERNEL_OUT"`。K27 目录需有原位源码、生成头文件和编译记录。该工具只重放 `vm_resident`、`linux64_host` 两个接入点和三个外部模块的构建。

打包时 `pack-kernel.py` 要继承同一组实验开关。模块还需[借页接口的附加 CRC](../.github/abi/yudi-5.10.272-loans.symvers)。安装工具核对 KC、`xnu.ko`、`yudi_dma16.ko` 和 `libxnu_m2v.so` 的标记及摘要。只给配套实验桌面传 `fki_loan=1`，安装与恢复模式保持关闭。只有显式选择借页配置才会启用此实验。

上节的 `YUDI_FKI_TEST_ARTIFACTS` 也支持借页构建。将三个模块放进 `modules/`，内核和 KC 放进 `guest/`，库和 `xm2v-hostcall` 放进 `pair/`。其余安装材料仍用测试夹具，生成的临时包仅供电脑验证。

## 启动边界复现

```sh
python3 -B tests/test_fki_extents.py -k budget_to_loader
python3 -B tests/test_fki_workflow.py
python3 -B tests/test_candidate_binding.py -k early_memory_preflight
python3 -B tests/test_auto_install.py -k split_preflight -k exact_kit_profile
```

第一个测试把预算脚本的输出传给实际 `yudi_ram_alloc` 和释放代码。三档模拟容量、三种模式、三档边界余量各测六种启动数据大小，合计 162 次。底层 FKI 分配用模拟地址，不能据此判断实机的 CMA 碎片或 GPU 负载余量。

## 尚未验证

设备上线后，先用可恢复的测试盘核对模块、KC 和宿主库的实际摘要，观察分段、共享映射和可用量。重复申请同尺寸缓冲，核对实际 GPU 写入、读回、围栏、最后一次释放、归还后重新借出。分别覆盖正常关闭、交出围栏后退出和访客停止后的延迟释放。缺失凭据的故障注入留在模拟环境。最小用例通过后再做组合验收和内存峰值对照。8、12、16 GiB 的预算均需对应设备的实测数据。
