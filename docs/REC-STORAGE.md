# 独立启动的存储与电量保护

独立启动前会核对工作盘旁的可用空间和电池状态。空间不足时先确认工作盘所在的宿主文件系统有余量。危急放电时接入电源，等状态稳定后再试。**保留已有的 `keystore.bin` 和工作盘**。遇到文件异常时先保全现场，不要清空、补零或用空白文件替换旧密钥。

## 检查发生在哪里

[橙狐入口](../tools/boot-menu/yudi-recovery.sh)的 `check` 和 `run` 会在核对当前启动包、工作盘与路径后，交给[只读预检](../tools/boot-menu/storage/preflight.sh)。它在进入原生显示、加载 XNU 之前执行，输出一行 `YUDI_STORAGE1`。橙狐内的调用约定为 `sh /system/bin/yudi-storage.sh "$release" "$disk"`。两个参数只能来自已核对的启动包和对应工作盘。

| 预检退出码 | 橙狐错误 | 处理 |
| --- | --- | --- |
| 0 | 无 | 允许继续。`warn` 表示余量紧张或放电时电量为 6–15%。`unknown` 表示读数缺失或不稳定 |
| 2 | `space` / 72 | 本次需新写入的载荷和密钥文件大于宿主可用空间 |
| 3 | `battery` / 73 | 电量为 0–5%，读取电量前后两次状态都为 `Discharging` |
| 4 | `storage` / 74 | 文件、目录或密钥状态异常。输出 `field` 定位。调用失败等其它错误也归 74 |

5% 和 15% 为本项目的启动策略阈值。电量来自 `/sys/class/power_supply/battery/{status,capacity}`。插拔电源时两次状态不一致，或缺少可信读数时，结果会包含 `unknown` 字段。多个条件同时出现时优先报告阻断原因。预检不驱动关机，不模仿 macOS 电池设备，也不监视会话中的持续放电。

- `available_kib` 取自状态目录所在文件系统的可用块数和块长。目录尚未创建时使用工作盘所在文件系统。
- `required_kib` 只计本轮新写入的数据量。载荷内容相同时 `reuse=1`，省下一次完整复制。密钥文件不存在时另计 1024 KiB。检查工作盘与密钥文件只读取元数据。字节比较仅针对配套的只读载荷。
- `sparse_estimate_kib` 用工作盘逻辑大小减去已分配的 512 字节块估算。压缩、共享块及稀疏区会影响估计，只提示潜在压力。检查不预分配磁盘。可用量等于需求量时也只提醒。文件系统元数据、配额、后续写入和 APFS 内部空闲量仍可能限制保存。

## 首次启动和替换载荷

[启动模板](../tools/device-launch/boot-probe.sh)在工作盘同级的私有 `.yudi` 目录中完成准备。首次创建密钥、安装或替换载荷都写入本次生成的临时文件。写入成功并刷盘后，核对密钥文件大小或比对载荷内容，再在同一目录内改名并同步目录。启动入口必须串行调用。已有密钥只接受无符号链接、单个硬链接且恰好 1 MiB 的普通文件。原有损坏文件会阻止启动，供手动恢复。

更换载荷时，先为原文件保留一个按 SHA-256 命名的硬链接 `.payload-previous-<摘要>` 并同步目录，再切换正式路径。相同归档可复用，冲突或保存失败会停止。旧内容仍会占用空间。脚本不自动回收历史载荷。普通失败与可捕获的中断只清理本次尚未发布且设备号与 inode 相符的临时文件。突然断电或强杀可能留下隐藏的暂存文件，下一次不会把它当作正式密钥或载荷。未验证来源的残留文件请保留。

要同时获得空间判断和写入保护，需要将新版模板重新绑定打入启动包，并随新版橙狐预检一起使用。单独更新橙狐不会改变旧启动包内的复制行为。

## 用户保存时的错误路径

[XnuDisk](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp)把逻辑扇区映射到宿主工作盘文件。短写从未写入的位置继续。无法完成时，调用方通过 IOKit 完成回调收到 `kIOReturnIOError`，只统计完整传输块。回调之前的请求受理成功不能用作保存成功的凭据。已经写入的部分内容不会被自动撤销。

`doSynchronize` 经 [linux64_disk_sync](../source/xnulinux/xnu-patches/0002-linux64-host-devices.patch) 和 [xnu.ko 的 DISK_SYNC](../source/xnulinux/xnu-ko/xnu_main.c) 请求 [FKI 同步当前工作盘](KERNEL.md)。宿主失败会回传 I/O 错误。是否实际发出同步请求仍由上层决定。当前驱动报告写缓存关闭，尚无证据确定每个应用和 APFS 在该配置下的同步时机。未保存的文字和突然断电后的恢复能力仍需单独验证。

## 离线验证

在仓库根目录使用 Python 3、Linux 基础工具和支持 C++20 的编译器。

```sh
python3 -B tests/test_fox_storage.py -v
python3 -B tests/test_fox_storage_sync.py -v
```

第一组以合成目录、电量和空间读数注入短写、空间耗尽、终止、目标冲突及归档同步中断，截取到刷写固件路径之前为止。第二组从工作树提取真实的访客读写、同步函数和宿主分发分支，使用模拟 IOKit 与 FKI 注入短写、中断、空间耗尽、I/O 错误和通道缺失。输出中的负错误码属于预期故障。测试只在 `out/rec-storage-1228/` 内使用临时文件，无需连接平板或准备镜像。

这组验证没有让真实设备掉电、填满存储或改动用户数据。橙狐实际文件系统的改名与目录同步、真实低电量读数和应用保存后的可恢复性留到实机验收。

## 会话中的通知候选

**当前默认镜像未启用。** 这一组可选组件在登录用户下通过 macOS 通知中心提醒，不操作前台窗口、特权控制台、文件内容和关机流程。系统通知权限与专注模式决定能否看到横幅。`notification=submitted` 只表示 `osascript` 接受了请求。需要先保存文档，空间告警出现时先确认目标卷还有足够余量。

| 来源 | 提醒 | 紧急提醒 |
| --- | --- | --- |
| 平板电池，前后均在放电 | 6–15% | 0–5% |
| 工作盘所在宿主文件系统 | 大于 256 MiB，至多 1 GiB | 至多 256 MiB |
| macOS 主目录所在的本地卷 | 大于 256 MiB，至多 1 GiB | 至多 256 MiB |

空间阈值只用于提醒。桌面脚本读取自己主目录的 `df -kP`，无法预测单个文档的写入量，也不覆盖外接盘或网络卷。即使没装试验驱动，主目录余量提醒仍可独立运行。

### 状态交接

1. [宿主采样](../tools/boot-menu/storage/office-sample.sh)由已核对当前启动包并持有独立会话锁的监视循环调用。候选装配时将它命名为 `/system/bin/yudi-office-sample.sh`，确认 `live` 和首帧后每 15 秒由同一循环调用一次 `sh /system/bin/yudi-office-sample.sh sample "$disk"`。停止前在同一会话调用 `sh /system/bin/yudi-office-sample.sh clear "$disk"`。不另开常驻宿主进程，采样失败不得中断当前用户会话。未启用时不要调用。
2. [宿主补丁](../tools/boot-menu/storage/office-host.patch)仅为这套实验提供 root 可写的 `rec_office`。其值为开机秒数乘以 16，加上宿主存储分级乘以 4，再加电量分级。0、1、2、3 分别表示未知、正常、提醒和紧急。无需向访客公开文件路径、文档内容或电池标识。清除时整字段置零。
3. [访客补丁](../tools/boot-menu/storage/office-guest.patch)为已有的 `XnuInput` 服务注册只读 `YudiOfficeStatus` 属性。[按需序列化](../tools/boot-menu/storage/office-guest.h)时经带版本标签的 `linux64_call2` 查询 833 号标量。没有新线程、键盘事件、共享画面写入或网络端口。旧宿主、非法值与缺失属性都视作未知。
4. 在普通登录用户的 macOS 终端里，从放有[提醒脚本](../tools/boot-menu/storage/office-agent.sh)的目录运行 `sh office-agent.sh --watch`。不需要 sudo，不自动添加登录项。按 Ctrl+C 结束，退出桌面、切换登录用户或 Finder 退出时也会停止。脚本每 15 秒查询当前用户卷和只读属性，必须收到两次递增的有效宿主时间戳才会评估平板状态。时间戳停止、变小或相隔超过 45 秒时，不根据旧样本发出新提醒。时间恢复后重新等待有效采样。
5. 同一轮的变化合为一条通知。每个来源独立记录本次已提示的最高等级，在升级到紧急时再提醒。两次连续有效的正常状态才会重新启用该来源的提醒。提交失败后等待约 60 秒再试，更紧急的状态可提前通知。状态只保存在当前进程内。

### 离线复现

在仓库根目录运行 `python3 -B tests/test_fox_storage_office.py -v`。5 项模拟覆盖采样和会话身份、通知合并、确认恢复与失联、失败重试与退出，以及真实的宿主处理分支和访客序列化回调。测试以模拟程序替换苹果通知、IORegistry、时钟、设备与文件系统读数。

可选交叉编译沿用[同批输入](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md)的 `DVM_TREE`、`NET_HEADERS`、`KERNEL_OUT` 和已启用分段内存、借页与 REC 无线的 `MODULE_BUILD`。最后一个变量是含 `graphics/host/Module.symvers` 和 `graphics/scanout-provider/yudi-scanout/Module.symvers` 的单个构建目录。输出必须是新目录。

```sh
B=out/rec-storage-office-example
mkdir "$B"
build=tools/boot-menu/storage/build-office.sh
bash "$build" guest "$DVM_TREE" "$NET_HEADERS" "$B/guest"
bash "$build" host "$KERNEL_OUT" "$MODULE_BUILD" "$B/host"
```

[构建脚本](../tools/boot-menu/storage/build-office.sh)只向新建的临时目录打补丁，按当前配套设置构建含键盘与笔的 arm64e `XnuInput.o` 和 ARM64 `xnu.ko`，分别保存输入与产物摘要。本轮编译完成，未生成可部署 KC。现有配套校验不会接受这两件独立产物，后续须将可选补丁及编译参数绑定进输入清单、重链接核验 KC、加入上述会话入口并重新装配匹配套件。实机待核查普通用户能否看到递增的 IORegistry 值、通知权限与横幅、休眠后旧值丢弃和退出时的清除。仅用合成状态验证阈值，无需耗尽电池或填满真实存储。
