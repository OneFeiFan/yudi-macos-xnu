# 26B123 原生无线队列与故障报告器

仅限离线诊断。默认构建、安装器、实机和现有以太网回退路径未改动。单独的队列版留作故障对照，**勿装机**。只有队列和报告器组合版可交给后续集成评审。联编通过还不能证明控制器已成功启动、菜单可见或网络可用。

## 起点与判断

本轮承接的实机记录为 13 次控制器 `start fails`、0 个 `YudiWifiAbi`。这组现象不足以反推出唯一失败点。既有 `family` 版本解决了控制器和站点的虚表类型匹配，系统类中有些默认实现仍然无法提供服务。

1. `IONetworkController::start` 经控制器第 312 槽创建工作循环。26B123 的 `createWorkLoop` 转到第 401 槽，默认返回假。第 215 槽 `getWorkLoop` 转到第 403 槽，默认返回空。驱动需创建真实的 `IO80211WorkQueue`，它继承 `IOWorkLoop`，可供后续命令门、定时器和原有事件源共用。
2. 同一启动函数在创建 IOReport 对象、配置控制路径日志之后，调用 `findAndAttachToFaultReporter`。当第 438 槽返回空且族内没有预置对象，代码再次检查失败后调用 `_panic`。这是同版内核的静态条件，并不表示实机已经发生过该故障。只接入队列会留下这条危险路径。
3. 系统 `IO80211FaultReporter` 要求 `CCFaultReporter`，后者依赖数据流和工作循环。`getEventCCStream` 提供的是 `CCLogStream`。现有头文件没有给出受核实的 CoreCapture 配置结构，不能将日志流强转成 `CCDataStream`。组合诊断件继承系统的 `CommonFaultReporter`，用 `IOLog` 记录故障码、行号及数值详情，不读取传入的诊断文本。两个 CoreCapture 回调操作均返回 `kIOReturnUnsupported`。该限制可能影响依赖完整捕获功能的客户端。

## 生命周期和边界

- `queue/owner.inc` 只允许本候选的一个控制器持有工厂引用。创建失败允许下一次匹配，重复创建使用原对象。网络父类在启动后另持引用，由其 `free` 负责释放。工厂会把首个成功对象记入全局默认槽，槽本身不持有引用。驱动只在最终清理时、当前值仍等于本实例时清空该槽，再归还自己的引用。硬件假设是一张无线网卡，同槽的外来驱动若并发写入，系统的独立 getter 和 setter 不提供原子比较交换，尚未验证多卡并发。
- `queue/reporter/reporter.inc` 在进入父级启动前完成分配和初始化。失败直接返回。启动期间第 438 槽提供借用对象，族内第 4 槽增加引用。父级启动失败时，仅当已请求且仍绑定本对象时才调用父级 `stop` 一次，避免未初始化时访问扩展区。正常退出沿用原先的站点与控制器顺序。父级在 `stop` 通过第 5 槽释放并清空，自己的引用在 `free` 回收。所有权回放使用模拟父级，无法代替真实 IOKit 半途失败测试。
- 两份配套均沿用 `family/link.py` 的输入校验、8 驱动及既有站点、笔与电源检查，只有 `controller-probe.o` 发生变化。471 个控制器槽、684 个站点槽通过真实链接校验，另核对 6 项继承和 3 个实际队列 API。组合件还核对 42 个报告器槽、与系统具体类一致的 39 至 41 槽契约和基类大小。原 SDK 第 16 槽地址差异依旧存在，解析到 `_RESERVEDOSMetaClassBase3` 与系统的 `OSMetaClassBase::Dispatch`。构建保留原校验和警告，新测试另核对报告器该槽的确切目标。
- `tests/test_fox_wifi_queue_contract.py` 读取新 KC 内的 Apple 同版接口，静态核对工厂、默认槽、失败释放、报告器挂接、空返回分支终点与退出操作。依赖 Python capstone 和本仓的 KC 解析器，仅适用当前 26B123。换版后若断言因指令变化不再成立，先复核新接口。

## 复现

在 WSL 主仓根执行。输入沿用现有本地配对材料。所有目标目录需为新的 `out/` 子目录。构建不写设备。旧 `family` 输入可用 `--family` 指定，必须与此次固定的 `65cd6ba2…` 一致。

```bash
set -eu
x=tools/boot-menu/wifi/queue
dest=$(mktemp -d out/rec-wifi-q.XXXXXX)
kit=out/rec-accept-1228/installer
args=("$kit" private/repro-1212/pair-clean/tools/kc-stock.unpack
      out/kc-source-1r38lndr out/ports-20261212/pad/drivers/common/network/include
      out/rec-join-1228/local-set/pen out/rec-wifi-return/guest
      out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui)
for suffix in '' _reporter; do
    nice -n 15 c++ -std=c++17 -I"$x" -Wall -Wextra -Werror -O1 \
      -fno-sanitize-recover=all -fsanitize=address,undefined -no-pie \
      "tests/test_fox_wifi_queue$suffix.cpp" -o "$dest/replay$suffix"
    "$dest/replay$suffix"
done
nice -n 12 python3 -B "$x/reporter/link.py" "${args[@]}" "$dest/reporter"
nice -n 12 python3 -B tests/test_fox_wifi_queue_contract.py "$kit/kernel" "$dest/reporter"
sha256sum "$dest/reporter/"*
# 仅在隔离复查旧故障时需要队列单项对照。严禁装机。
# nice -n 12 python3 -B "$x/link.py" "${args[@]}" "$dest/guest"
```

本地证据保留在 `out/rec-wifi-queue/`。该目录和私有输入均不纳入源码发布。`queue.json` 与 `reporter.json` 分别记录 `rec-queue-v1`、`rec-queue-reporter-v1`，不能混用。两个 ASan/UBSan 回放分别分配五个对象并全部回收。确切回执见 `owner.log`、`report-owner.log`、`contract.json` 和 `SHA256SUMS`。

| 相对路径 | SHA-256 |
| --- | --- |
| `guest/kc.bin` | `b00cb9e97a50d439ab5099f1dac2d8d3e3b778f200e22374e711f0f41d8125f0` |
| `guest/queue.json` | `5decb46b0bd43e3b01e22d41d70f65df8e3d90b8f6003b74aa7181e9c3d732a0` |
| `reporter/kc.bin` | `32e0c41cf12b531f216b858c15f224a6f0e16dd15bf16014ae417ec15db154a1` |
| `reporter/reporter.json` | `096a0eb5180b2033cb090e013ecfdba2c269f8826f7be4712a4b730e6c525894` |

后续先完成选装件身份绑定与回退评审。若获准做实机最小验证，核对所加载的组合 KC、真实系统日志和注册树中的控制器、站点及工作队列，再看系统菜单。控制器若未注册，先定位 IOReport、控制路径日志或后续命令门的首个失败处。无线选择仍沿用用户明确确认，不能从控制器已注册推断已授权关联。

## 首次接口发布候选

`queue/publish` 在上面的组合版本上只替换 `station-probe.o`。启动失败的 13 条日志没有证明系统已走到接口注册。以下缺口来自同版内核、驱动源码与故障回放，不能把它认定为已观测到的实机根因。

### 启动前提

- 26B123 的 `IO80211InfraInterface::init()` 调用 Skywalk 父类初始化并另建 Infra 扩展。传入 MAC 的初始化重载复用已分配的 Skywalk 扩展，但仍由 `initIvars` 清零其中的 240 字节，再写入 MAC。因此保留这两次调用，角色 1 和接口 ID 继续在填好 MAC 之后设置。
- `attachInterface` 在角色为 1 且控制器尚未记录主接口时保存它。仅返回真只能说明类型转换成功。后续仍要完成站点启动、队列注册和 BSD 接口检查。
- 站点父类通过控制器第 403 槽取得并持有无线工作队列，Infra 内三个定时器调用点复用此队列。若系统启用了链路断开去抖，且对应定时器分配失败，系统类会调用 `_panic`。这是固定版本内核中有条件的失败路径，未在设备上观测到。没有改动此检查，不能从离线链接保证真实分配一定成功。

### 修复范围

此前控制器成功后只进行一次内部 `match`。第一次 `bindBSD` 失败会释放包池和队列。以太网线程随后看到同代控制器已经匹配，不再重新发布。旧版回放把时钟推进 10 秒，仍无 BSD、无已安排的计时器、无再次匹配。依赖菜单操作再次发起注册有先后矛盾，系统可能尚无可选接口。

候选在首次匹配后复用站点工作循环和扫描计时器，额外尝试至多四次，延迟依次为 250、500、1000、2000 毫秒。连续时钟达到 8 秒时不再开始新重试。已经发出的注册仍按原有 2 秒等待和撤销逻辑处理。处理顺序如下。

1. 注册已成功提交但 BSD 尚未出现时，仍由原来的观察器等待。持有人没有撤销完毕，不能创建第二组队列。
2. 首次绑定失败或等待超时并成功撤销后，扫描优先。扫描完成后才重新安排剩余机会。每次都检查站点身份、无线状态和现有队列，短暂忙碌也计入次数。
3. 首次发布成功、身份失效、进入选择、取消、离网或停止后结束本轮。不会通过这条路径申请关联、收包、借用以太网或推断用户确认。永久无效的接口契约、计时器失效、无法撤销的旧持有人和超出窗口的故障不会被无限重试。

### 复现和证据

沿用前面的 `x`、`kit` 和 `args`，默认读取本机 `out/rec-wifi-queue/reporter`。可通过 `--reporter` 指向另一次同摘要构建。测试只生成隔离投影，使用现有桌面回放代替 IOKit 父控制器，确认匹配事务与组合件一致。被测站点、计时器分派、注册和回收代码来自真实投影。时间、BSD 和无线回执由夹具提供。

```bash
next=$(mktemp -d out/rec-wifi-next.XXXXXX)
prior=out/rec-wifi-queue/reporter
YUDI_PUBLISH_PRIOR=1 nice -n 15 python3 -B tests/test_fox_wifi_queue_publish.py
nice -n 15 python3 -B tests/test_fox_wifi_queue_publish.py
nice -n 12 python3 -B "$x/publish/link.py" "${args[@]}" "$next/guest" --reporter "$prior"
nice -n 15 python3 -B tests/test_fox_wifi_queue_station.py "$kit/kernel" "$prior" "$next/guest"
```

本次证据在 `out/rec-wifi-next/`。`old.log` 和 `new.log` 是 ASan/UBSan 对照。新件覆盖首次拒绝、扫描抢占、短暂忙碌、BSD 迟到、四次重试耗尽、世代变化、长睡眠、离网和带待决计时器停止，全程保持以太网可用且未提交 JOIN。`station.json` 记录真实 KC 中的初始化和调度检查。

| 相对路径 | SHA-256 |
| --- | --- |
| `guest/kc.bin` | `8799c6dcf819bc43131e954ce617c9612157353b7f7c512843270750956c6526` |
| `guest/publish.json` | `c54d8704b77df7973180135fa52763edfeef05b73d7d262f3ca705c6dd6ae86c` |

`rec-queue-publish-v1` 仍为单独候选，未修改默认镜像或安装器。实机需按控制器、站点、BSD 以及原生菜单的顺序分别确认。若控制器对象仍为零，优先检查父类启动的工作队列、IOReport、日志和报告器阶段。若控制器和站点都存在而无 BSD，记录 `initial publication retry result` 及 `deferred registration result` 和同一站点身份，检查包池和注册返回值。接口可见也不表示已关联或取得 DHCP 地址。

## 控制器启动前的真实日志流

**此前的接口发布候选仍有一个更早的启动阻塞。** `8799c6dc` 处理的是站点首次注册，它继承了第 430 槽 `getLogger() const` 返回空的实现。固定 26B123 的 `IO80211Controller::start` 先取这个值填入族内全局槽，再创建 IOReport 监视器。监视器又调用同一槽，空值会让初始化返回假。随后 `createIOReporters` 返回 `0xe00002bc`，父级启动返回假。由此可知，若执行到此处，旧组合件不会进入后续站点发布。之前实机日志没有这个细分位置，不能断定每次实机失败都到过这里。

### 修复与保留项

- 族内的 `setupControlPathLogging` 位于监视器成功之后，事先调用 `getEventCCStream` 无法解决这个顺序。本候选在父级启动前从本机 CoreCapture 工厂申请一个独立的 `CCPipe` 和 `CCLogStream`，启动成功才把实际流提供给第 430 槽。保留原来的工作循环、数值报告器、站点和首次注册修复。此前明确不支持的 CoreCapture 故障回调依旧不支持。
- `queue/logger/audit.py` 根据同一 KC 的 `setupLQMLogging` 检查 848 字节与 856 字节的调用参数、管道属性、流类型、虚方法目标和工厂调用。未设置调试级别，采用本项目的名称，容量字段沿用 4 MiB。这个数值不代表实测常驻内存。仅用工厂分配内核对象，不读写对象内部偏移。类型零的通用流工厂本身调用 `CCLogStream::withPipeAndName`，此处直接调用该类型工厂。两个输入描述符只在创建阶段分配，最后统一释放。
- 日志创建前和管道启动后都检查族内全局槽，已被占用时拒绝本次启动。退出只清理仍指向本实例的借用指针。该槽只有分开的 getter 和 setter，不能保证多卡并发抢占安全。当前只面向已有单无线设备方案。
- 若父级已经发布本实例日志，却在取得报告器前失败，控制器也需要执行一次父级 `stop`。已有报告器回滚若执行过 `stop`，不会再执行第二次。创建站点失败、正常停机或最终兜底退出均会清理所持日志。管道可能持有控制器，不能只靠最终 `free` 打破引用关系。成功绑定前没有伪造监视器或关闭其他检查。
- 实际托管 KC 的 IOTimerEventSource 对应根内核实现与库存 KC 的指令位置不同，故额外检查直接使用新托管 KC。断链去抖计时器需要非空队列、回调和成功的系统初始化，其中还要分配内核 `thread_call`。当前第 403 槽给出真实队列，回调来自系统族。系统 `IO80211TimerSource::init` 调用 `addEventSource` 后直接返回真，没有检查调度器返回值。因此只凭成功分配不能确认计时器会触发。没有改写 Apple 族、关闭去抖或新增一套计时器。

### 验收与重放

沿用上面的 `x`、`kit` 与 `args`。默认配对目录为 `out/rec-wifi-next/guest`。必须是前一节的原始 `8799c6dc` 与 `publish.json`。仅替换 `controller-probe.o`，无线站点、其他驱动和输入身份保持不变。

```bash
logdir=$(mktemp -d out/rec-wifi-logger.XXXXXX)
pub=out/rec-wifi-next/guest
nice -n 15 c++ -std=c++17 -Wall -Wextra -Werror -O1 -I"$x" \
  -fno-sanitize-recover=all -fsanitize=address,undefined -no-pie \
  tests/test_fox_wifi_queue_logger.cpp -o "$logdir/replay"
"$logdir/replay"
nice -n 12 python3 -B "$x/logger/link.py" "${args[@]}" "$logdir/guest" --publish "$pub"
nice -n 15 python3 -B tests/test_fox_wifi_queue_logger.py \
  "$kit/kernel" "$pub" "$logdir/guest"
```

`out/rec-wifi-logger/` 中的 `old.log`、`link.log`、`replay.log`、`timer.json` 和 `SHA256SUMS` 保存本地证据。原件无上述六项日志导入，新件六项均可解析。ASan/UBSan 回放在模拟引用、IOService 工厂及全局槽上运行生产所有权代码，覆盖 12 种成功、冲突、创建失败和退出情形，未残留管道或流。模拟不代表 CoreCapture 在实机已接受本项目的工厂参数。

| 组合件 | SHA-256 |
| --- | --- |
| `guest/kc.bin` | `eca56d92574eb9f7aebb8cbe73d47133f043bbdfad8484d9b5ef8635b2845a29` |
| `guest/logger.json` | `9ec1eeeaec7f28472a97c249d3ba6e8d96e566c99b754f2f554afe6bd5cb6d9c` |

此件为独立的 `rec-queue-logger-v1`，没有更改默认包和设备。后续实机核对加载身份后，使用 `YudiWifi: CoreCapture log unavailable before parent start`、`controller start failed logger=… stopped=…` 和 `parent started, station setup failed` 区分创建失败、父级失败和站点失败。日志位只能证明是否已观测本实例的全局流，无法替代成功注册。继续核对真实控制器、站点、BSD 和菜单，不主动联网。

## 已开启的无线站点再次收到开启请求

在 26B123 的 `SET_POWER` 回退路径上，系统会传递 24 字节的请求，调用控制器第 418 槽。只有成功后，系统才会通过第 366 槽发送事件 1。同版 AppleBCMWLANCore 在状态已经相同时允许直接返回。原候选连这种请求也一律拒绝。`assoc/audit.py` 在实际配套的系统类和新 KC 上核对这条分支，无法证明系统已在实机上选择该分支。

`assoc/already-on.inc` 只接受本站点、活动控制器、版本 1、单无线设备、请求值 1 且同一身份的实时 R2 回报已开启。它不写电源，不重复发事件。关闭、从关闭切到开启、繁忙、站点不匹配、会话或 MAC 变化都会被拒绝。此改动不会赋予联网权限，也没有消除对队列、登记、去抖计时器和实际扫描的实机验证需求。

沿用前文 `x` 和 `args` 定义，并保留上轮 `out/rec-wifi-next/guest` 与 `out/rec-wifi-logger/guest`。下列命令只在新的输出目录操作。

```bash
a="$x/assoc"
u=$(mktemp -d out/rec-wifi-assoc.XXXXXX)
prior=out/rec-fki-end-1228/candidate
ui=out/rec-desklife-1228/ui
nice -n 15 c++ -std=c++17 -Itools/boot-menu/wifi -Wall -Wextra -Werror -O1 \
    -fno-sanitize-recover=all -fsanitize=address,undefined -no-pie \
    tests/test_fox_wifi_queue_on.cpp -o "$u/replay"
"$u/replay"
nice -n 12 python3 -B "$a/link.py" "${args[@]}" "$u/guest"
python3 -B "$a/check.py" "$u/guest" "$ui"
nice -n 15 python3 -B "$a/overlay.py" "$prior/installer" \
    out/rec-airfix-1228/native/projection "$u/guest" "$ui" "$u/overlay"
nice -n 15 python3 -B tests/test_fox_wifi_queue_on_pair.py "$prior/installer" \
    "$prior/prepared/kit-fd25f84d143927dd.tar.gz" "$u/guest" "$ui" "$u/overlay"
```

相对 `eca56d92`，只有 `controller-probe.o` 改变。`out/rec-wifi-assoc/` 保存 `link.log`、`replay.log`、`check.json`、`overlay/proof.json` 与 `binding.log`。两份配套回执都能通过实际校验函数，11 组错误组合或缺失字段均被拒绝。旧回执来自 fd25f84d 运行包，模拟的新回执仅在内存替换 `kc_sha256`、`desktop` 和 `switch`。本步未重新封装运行包。

| 文件 | SHA-256 |
| --- | --- |
| `guest/kc.bin` | `2da6c60fa8a5845152a3bf51e5d73bc26f2cb31f8d3f6054703dbde9d6fb090c` |
| `guest/on.json` | `080cba4143e2b815d003743dbcc0de9507cbd2d01b2324f819d78cdabd68c1ed` |
| 新启动脚本 | `0c3ee6a053b18b8fd596174f0a20e4f6020c3b017d517a7871177e9a33868944` |
| `overlay/projection/switch.json` | `a2628fd7ad7a8e515d96e2e02e4276923223f29eb91922d2d7358d5f16bcc47d` |

`overlay.py` 只对已锁定的这组安装器输入生成可选增量。集成时在副本叠加 `overlay/updates/` 下的五个文件，更新 `power-wake/pair.py` 与 `wifi/switch/menu/release.py`，补入 `wifi/queue/assoc/` 下的 `check.py`、`on.lock.json`、`menu.lock.json`。前三套菜单配置、站点、桌面助手及交换包不变。新菜单 `two-open-on-v1` 需要新启动脚本，仍须重新封包、生成清单、重打带相应脚本的 recovery 并做成套校验。不要直接替换现役 KC。现阶段未部署，也未证实原生菜单能启动、搜索或联网。

## 真实配套启动包

上一节的五文件投影只负责选择，首轮生成的实际运行包 `8fff8c66` 仍遗漏了原生模式。安装器的 `device-launch/bind-candidate.py` 原先只接受 `desktop-family-v1` 并为它追加 `rec_wifi_native=1`。新回执 `desktop-on-v1` 能通过无线校验，却会走普通网络路径。

[原生模式投影](../tools/boot-menu/wifi/queue/assoc/native.py)只修改新安装器副本的两个入口。绑定时要求指定 KC、配套桌面锁、启用无线的标志和回执全部一致。准备完成后，`rec-local.py --check-pair` 直接检查归档中 `boot-probe.sh` 的实际参数，漏参或重复都拒绝。老版回执仍按原有路径处理。开启原生模式仅选择驱动，不代替橙狐授权或桌面确认。

[增量生成器](../tools/boot-menu/wifi/queue/assoc/kit.py)从 `917d5ad6` 镜像提取 LZ4，原位替换 CPIO 中唯一完整匹配的 `system/bin/yudi-recovery.sh`，只改其中等长的 KC 摘要。沿用固定版本的 `storage/first/image.sh`、OrangeFox 打包工具和公开实验测试键，核对原件和新件的 AVB 签名、分区配置及实际解包内容。没有改动启动内核、设备槽位、界面或首取包，未合入后续存储和内存试验件。

### 本地复现

在主仓根使用上节 `out/rec-wifi-assoc/{guest,overlay}`。首次重建还需 `out/rec-fki-end-1228/candidate/{installer,prepared}`、`out/rec-airfix-1228/native/image`、`../yudi-orangefox/orangefox_16` 的只读工具与公开测试键、`out/fox-image-1227/candidate/objects` 的已编工具。运行包使用同一台测试机已核对的 `private/independent-1227` 安装记录、`out/rec-join-1228/local-set` 私有输入与上节的 WLAN、电源、桌面产物。没有自己的配套安装状态时不要借用别人的运行包。本地状态、归档、固件和镜像不得上传。

[一键入口](../tools/boot-menu/wifi/queue/assoc/package.sh)复现分段执行的命令。参数为一个未占用的新名字，输出在 `out/rec-wifi-on-kit/名字/`。已有本轮逐字节锁定的 `f9120ebd` 镜像时，可以用第二条命令省去重新压缩，二选一即可。

```bash
a=tools/boot-menu/wifi/queue/assoc
bash "$a/package.sh" fresh
# 或复用已核验的同一镜像
bash "$a/package.sh" reuse out/rec-wifi-on-kit/final/image
```

[实物验收脚本](../tests/test_fox_wifi_assoc_kit.py)调用实际 `check_pair`，并与同台机器旧包的加载参数、文件表和回执逐项对比。它不解出或执行归档内容。既有的漏参反例在本机单独标为 `negative/REJECTED.txt`，仅用于负例，禁止部署。

```bash
o=out/rec-wifi-on-kit
TMPDIR="$PWD/$o" nice -n 15 python3 -IB tests/test_fox_wifi_assoc_kit.py \
  "$o/final" --missing-native "$o/negative/prepared"
```

### 本轮结果

唯一用于后续评估的目录为 `out/rec-wifi-on-kit/final/`。本机启动包标识与设备配置绑定，以下摘要用于这次离线交接。

| 实物 | SHA-256 |
| --- | --- |
| `image/recovery.img` | `f9120ebd69c263bb6a7513c31e48bf0b78dc6868477bab2d3b60a08cd6db2473` |
| `installer/SHA256SUMS` | `c6ffeb47abc18b8336612612d35b85b6922d37b1a64d909adbb0f7afa81eb802` |
| `prepared/kit-45359a8bc7cd9d8f.tar.gz` | `c1c6cfa3ac9fecf7f379e99f99f9e67c75d4c7efd713304162ba9f8c49bec681` |

- `build.log` 为初次 AVB 构建和回读记录，`final.log` 记录复用同一镜像并生成最终安装器。`kit-final.log`、`pair.json` 为最终运行包和实物检查。上面的一键入口已做 shell 语法检查，实际生成与验收分段执行。
- 实际拉起脚本含一次 `rec_wifi_native=1`，对旧 `fd25f84d` 的 `boot-probe.sh` 比较只变更 KC 摘要。80 项安装文件中 76 项不变，变化为 `firmware/kc.bin`、`boot-probe.sh`、`REC-INPUT.json`、`REC-INPUT.sha256`。仍为 8 核、原 `xnu.ko`、原 WPA 站点、桌面确认器和首取 ZIP。回读 18 项 ramdisk 只有拉起脚本不同。
- 旧镜像配新包、新镜像配旧包、缺少原生模式的首轮实包均被实际校验器拒绝。未刷写、未启动，也没有连接热点。后续要确认实际加载标识、控制器和站点注册、原生扫描回报及用户主动确认后的联网和离网。不能以参数存在代替这些结果。
