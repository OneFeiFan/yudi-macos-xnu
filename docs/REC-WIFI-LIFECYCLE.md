# 独立模式的 Wi-Fi 控制器生命周期

**当前仅供离线开发。** 此实验能把控制器和站点一起链接，并在模拟的 IOKit 环境中完成扫描和退出。默认探针没有自动匹配项。WIFI-4 仅给一次性链接检查添加了匹配项，没有替换 `en0` 或安装用的无线包。系统菜单、CoreWLAN 的接收和真实热点连接都没有通过实机验收。

## 能接通的部分

[入口](../tools/boot-menu/wifi/wifi-lifecycle.h)必须由可信的提供者显式调用。`yudi_wifi_start_radio(provider)` 只接受有效提供者，内部通过已有的无线状态通道读取 `wlan0` 地址。没有可信地址就不启动。请勿将此实验添加到启动包。

1. [控制器](../tools/boot-menu/wifi/controller-probe.cpp)检查提供者、有效单播地址和无线电状态。状态过期、忙碌或无线电关闭时拒绝启动。挂接后先启动控制器，再要求有效的工作循环。
2. [站点](../tools/boot-menu/wifi/station-probe.cpp)按会话分配扫描上下文和定时器，初始化站点地址，分别连接 IOKit 提供者和无线控制器。26B123 中 `attachInterface` 只准备控制器并记录接口。扫描管理器由 `IO80211InfraInterface::start` 初始化，所以必须显式启动站点。两者都成功才调用各自的 `registerService`，请求系统匹配。
3. 扫描、取消和关闭经同一 `IOWorkLoop` 调度。接单前重新核对无线电。每次定时回调最多处理 8 条结果，沿用 [WCL 过滤和消息](../tools/boot-menu/wifi/wcl-scan.h)及 [Linux64 客户端](../tools/boot-menu/wifi/scan-client.c)。扫描截止时间为 20 秒。只有成功接单的请求才发送完成事件，空结果也会完成。初次设定定时器失败时只清理请求，避免额外发出成功事件。
4. `YW_END` 返回忙碌时最多再安排 4 次间隔 5 毫秒的异步尝试。超出上限后回报错误并保留旧票据。下一轮须先清理旧请求，不能覆盖它。退出期间最多直接尝试两次。若宿主仍忙，记录失败，不能认定宿主票据已回收。若关闭时工作循环本身不可用，先移除事件源，再有限清理票据，不从循环外发事件。
5. 拥有者在控制线程调用 `yudi_wifi_terminate_radio` 请求异步退出。系统拒绝请求时保留原引用。按 IOKit 的父子关系先停止站点、移除定时器和无线接口，再释放控制器持有的引用。注册完成后的 `detach` 交给系统，避免重复拆卸。

## WIFI-3　无线地址与会话

[恢复端采样](../tools/boot-menu/wifi/scan-run.inc)只读取同一 `wpa_supplicant` 已存在的 `wlan0` 实例。采用当前生效的 `own_addr`，即使系统为隐私随机化了该地址，也不改用 `perm_addr`。拒绝全零、组播、与热点 BSSID 相同或来自其他接口的地址。没有读取 Android 以太网或 `en0` 的地址。无可用地址时，原无线状态查询和普通扫描仍可独立工作。

[协议](../tools/boot-menu/wifi/scan-abi.h)复用 `/dev/xnu-wifi` 和 Linux64 调用 832，不增加轮询进程或额外控制入口。每个状态包沿用一次性宿主票据。第一个有效票据同时作为本次接口的会话标识。后续回复只有在[宿主](../tools/boot-menu/wifi/scan-slot.h)和生产端都确认原会话且地址不变时才延续。宿主重载、生产端重启、地址变化、接口撤销，或 1500 毫秒内未获得新鲜样本，都会使旧绑定失效。

| 配套 | 状态与地址 |
| --- | --- |
| 新版两端 | R2 查询 40 字节、报告包 56 字节。无线状态、当前地址和会话标识同时返回。 |
| 新生产端配旧宿主 | 仅在读取新长度明确返回 `EINVAL` 后，改用 R1 的 32 字节报告。忙碌、短读或错误标记不触发降级。 |
| 旧生产端配新宿主 | 原无线状态可用，不返回曾读到的旧地址。 |
| 旧访客配新宿主 | 保持 R1 的 16 字节状态查询，扫描和连接的记录布局不变。 |
| 新访客配旧宿主 | R2 失败时清空输出并拒绝控制器注册。普通的 R1 状态和单次扫描仍可用。 |

[访客](../tools/boot-menu/wifi/scan-guest.cpp)在控制器初始化和站点发布前、读取硬件地址、发起扫描、读取结果批次和上报成功前核对会话。失效后需要拥有者终止旧服务，再根据新状态启动，不静默替换地址。访客的一次性诊断只输出 `YUDI_WLAN_ADDRESS status=<状态码>`，其中 1 表示已取得当前有效地址。它不打印地址，也不代表服务已注册。

## 如何复现

在主仓根目录用 Bash 运行下面的[回放](../tests/fox_wifi_lifecycle.cpp)。它直接编译本次两个探针的实现，用内存中的 IOKit 对象和定时器替代真实系统，使用既有的扫描客户端与宿主槽位逻辑。它不访问设备。

```bash
set -euo pipefail
W=tools/boot-menu/wifi
E=out/rec-wifi-address
mkdir -p "$E/tmp"
export TMPDIR="$PWD/$E/tmp"
opts=(-Wall -Wextra -Werror -O1 -g -I"$W" -fsanitize=address,undefined
      -fno-sanitize-recover=all -fno-omit-frame-pointer)
gcc -std=gnu11 "${opts[@]}" -c "$W/scan-client.c" -o "$E/client.o"
g++ -std=c++17 "${opts[@]}" -no-pie tests/fox_wifi_lifecycle.cpp "$E/client.o" -o "$E/lifecycle"
"$E/lifecycle" | tee "$E/replay.log"
```

[离线 arm64e 链接](../tools/boot-menu/wifi/controller-abi.py)使用[无线实验的既有依赖](DUAL-BOOT-STUDY.md#从源码复现无线实验)。变量 `KIT` 指向同版的解压安装包。使用匹配的 26B123 原始 KC、K27 构建数据库和 IONetworkingFamily-188 头文件。临时 KC 在检查后自动删除。

```bash
python3 -B "$W/controller-abi.py" "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
    >"$E/pair.json" 2>"$E/pair.log"
```

### 连同 WPA、宿主和诊断访客离线构建

从仓库根目录继续。准备未使用的输出目录、同版平板内核编译目录和编译器。`WPA_DEPS` 指向已有的 Ubuntu 源码与依赖缓存。下面的命令先在本地逐项验证文件，缺项时直接退出。使用的 `KIT_ZIP` 须与 `KIT` 配套。

```bash
mkdir -p "$E/station/deps"
while read -r hash rel; do
    name=${rel##*/}
    printf '%s  %s\n' "$hash" "$WPA_DEPS/$name" | sha256sum -c --quiet -
    cp "$WPA_DEPS/$name" "$E/station/deps/$name"
done < "$W/ubuntu-arm64.sha256"
YUDI_REC_SCAN=1 YUDI_WIFI_JOBS=1 bash "$W/build.sh" "$KIT_ZIP" "$E/station"
YUDI_REC_SCAN=1 YUDI_GRAPHICS=b13 YUDI_FKI_EXTENTS=1 YUDI_FKI_LOANS=1 \
  ACK_BIN="$ACK_BIN" MAKEFLAGS=-j1 bash tools/build-kmods.sh "$KERNEL_OUT" "$E/modules"
python3 -B "$W/build-scan-kc.py" "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$E/guest"
d="$E/station/wpa"
cc -std=gnu11 -O2 -Wall -Werror -I"$d/wpa_supplicant" -I"$d/src" -I"$d/src/utils" \
  tests/fox_wifi_address.c -o "$E/producer"
"$E/producer"
python3 -B tests/test_fox_wifi.py RecoveryWifi.test_radio RecoveryWifi.test_station_lifecycle \
  RecoveryWifi.test_station_scan RecoveryWifi.test_stale_guest_headers_rejected_before_copy
```

[WPA 回放](../tests/fox_wifi_address.c)使用本次打过补丁的真实结构，替换所有文件描述符操作，不会读取用户地址或访问设备。[宿主槽位](../tests/fox_wifi_radio.c)和[访客边界](../tests/fox_wifi_guest.cpp)用受控票据演练混用版本、过期、重放、忙碌和错误应答。无线进程、宿主 `xnu.ko` 和单次诊断 KC 分别生成 AArch64、AArch64 和 arm64e 产物。此诊断 KC 没有加载控制器或站点实验类。

## WIFI-2 和 WIFI-3 的验收边界

- 合成回放通过 12 个启动失败点的逆序清理、取消、拒绝终止、退出时存在未完成请求、关闭工作循环失败、重入、超时、空扫描和 9 个热点分两批送达。ASan 和 UBSan 没有报告错误。该回放是单线程模型，无法证明实机线程和异步对象寿命正确。
- 链接检查约束两类的 `start/stop` 为 190、191 槽，`registerService/terminate` 为 188、198 槽，`attach/detach` 为 212、213 槽。站点沿用消息入口 366、初始化 425 和扫描入口 614。仅检查符号签名、入参布局和链接，尚未在系统内核验证事件载荷复制和回调时机。
- SDK 的第 16 槽与 26B123 的 `Dispatch` 不同，现有以太网、控制器、站点三个类各有这一项差异。本次保留该检查。201 个纯虚入口仍只有 5 个实现业务逻辑。其他入口继续显式拒绝。新对象不能直接发布。
- 仍需在实机核实 `wlan0` 是否连续提供有效本站地址，还缺可信提供者、可验证的数据收发路径、所需电源和能力回报，以及服务注册与退出时序的实证。菜单可见、扫描完成、关联、获取地址和真正联网应分别验收。

## WIFI-4　核对系统接口与报文边界

**真实内核离线链接通过，尚不能在菜单里使用。** 向 IOKit 登记控制器与站点后还需要向 Skywalk 提交收发队列和包池。26B123 上从系统继承的 442–446 槽均返回空指针，449 槽报告零条发送队列。旧代码只调用 `registerService`，没有请求创建 BSD 网络接口。

### 本轮改动

- [交叉编译检查](../tools/boot-menu/wifi/controller-abi.py)仅在显式传入 `--interface` 时启用 `YUDI_WIFI_INTERFACE=1`，在临时集合中为 `YudiWifiAbi` 添加单独的 `IOResources` 匹配。匹配依赖现有 `XnuEthernet` 发布的资源。启动时重新向调用 832 读取 `wlan0` 的有效地址和会话。配对器回读集合的预链接字典，逐项比对两个匹配项。没有把实验控制器、站点或匹配项放入部署包。
- [接口检查](../tools/boot-menu/wifi/interface-abi.py)核对同版 KC 导出、相应槽位、描述头版本 1、长度 304 字节及地址偏移 264。只接受由队列提供者填写的描述，未核实的字段不能自行补零。给定受控输入后，[站点](../tools/boot-menu/wifi/wifi-interface.inc)调用 `registerInfraEthernetInterface`。登记后须从第 293 槽读到 BSD 接口、再核对当前地址与会话。任一步未满足就请求撤销。若系统异步生成接口，当前保守检查可能提前撤销，须以实机回执进一步判断。
- [报文入口](../tools/boot-menu/wifi/wifi-interface.h)在站点既有工作循环内串行执行。`bind` 返回站点代次和队列序号。`check` 检查接口与关联，无法保证链路已有路由。`transmit` 校验帧长、源地址与整帧发送结果。`receive` 检查目的地址，收包后再次核对关联状态，失效的数据清零。两者复用现有 `linux64_net_send/recv` 调用 816、817。`unbind` 成功才释放持有者，失败保留引用并阻止旧队列继续收发。
- 现有 `XnuEthernet` 独占 `xnu0` 的单一收包队列。若 `XnuEthernet` 资源存在或无法确认资源服务，实验路径拒绝收发，避免两个消费者抢包。这意味着本轮共存配置下无法进行真实报文收发。
- 修复一处仅靠关联完成回执可能误报成功的路径。结束请求时须同时看到当前站点仍关联。实验版在已登记队列或明确报告过关联后，复用原扫描定时器，空闲时每 250 毫秒核对一次。短暂忙碌不触发离线事件。识别到失效后冻结旧队列，恢复关联也不能复用旧序号。仅对本次确实报告过的关联发一次链路撤销通知。两次采样中间短暂丢失又恢复、同一地址和代次内换热点，仍可能无法从当前状态包辨认。

### 复现

仓库根目录下执行。第一条仅需 Python 3、C11 和 C++17 编译器，可直接用于 CI。后续命令另需 Capstone 和上文的配对输入，均不访问设备。输出目录用于保存回执，临时 KC 会自动移除。

```bash
python3 -B tests/test_fox_wifi.py RecoveryWifi.test_skywalk_interface RecoveryWifi.test_station_lifecycle -v
E=out/rec-wifi-interface
mkdir -p "$E/tmp"
TMPDIR="$PWD/$E/tmp" python3 -B tools/boot-menu/wifi/controller-abi.py --interface \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/interface.json" 2>"$E/interface.log"
```

`interface.json` 的 `prelink_personalities` 应同时包含 `XnuEthernet` 和 `YudiWifiAbi`。`interface.log` 应显示 arm64e、原八个驱动、FKI 配对校验通过。前述 16 槽差异仍然存在。[模拟用例](../tests/fox_wifi_interface.inc)覆盖匹配入口、缺少队列、登记失败、无 BSD 接口、地址变更、撤销重试、以太网排他、短写、迟到回调、收包中断关联和仅发一次断链事件。合成测试替换了 IOKit、Linux64 报文及无线状态回复，另用 ASan 与 UBSan 检查了同一入口。

### 还缺什么

1. 需要具备生命周期保证的真实 Skywalk 队列提供者。当前 SDK 没有 `IOSkywalkPacketBufferPool::PoolOptions` 和完整 `RegistrationInfo` 头文件。已核对部分字段，尚缺实际的池构造、提交和完成回调、报文分片及归还规则。现有一条提交、两条完成队列的实验参数仅在模拟环境核对过。不要给系统传模拟对象。
2. 在可恢复的独立候选中完成 `xnu0` 所有权的唯一交接，验证先停止并排空旧消费者，再允许新队列调用 816、817。保留原候选及回退路径。当前资源存在检查不提供动态交接锁。
3. 实机还需核对匹配时机、真实接口、菜单、断网恢复及报文。若启动时尚无有效地址，当前匹配会失败，未提供自动重试。提供者正常退出前必须停回调并成功解绑。强制退出且系统拒绝撤销时宁可保留队列持有者，仍须补上收尾重试。

## WIFI-5　单一收发者与超时归还

**交付范围是离线传输交接。** 系统的 `en0` 兼顾 TimeSync。保留它的内建标识、匹配项和原有收包线程。只有 `--handoff` 才在临时目录对 [XnuEthernet](../source/xnulinux/kexts/XnuEthernet/XnuEthernet.cpp) 的副本应用[独占补丁](../tools/boot-menu/wifi/net-handoff.patch)。普通构建、`--interface`、单次诊断和联合安装都不应用补丁。

### 谁能取包

1. `XnuEthernet` 成功启动原收包线程后才发布 `YudiXnu0Gate`。实验控制器匹配该服务，不能凭资源是否存在就取包。工具检查输入摘要及原驱动配置，替换临时集合中的单个以太网对象，逐一检查五个新编译对象的导入，要求只有 `XnuEthernet.o` 引用 `linux64_net_send/recv`。
2. [移交逻辑](../tools/boot-menu/wifi/net-handoff.inc)在每个以太网实例中复用 `fTxLock`。旧 RX 从开始读取到 `inputPacket` 结束都占用收包权，交付给网络栈时释放互斥锁，允许栈回调发送。无线请求用非阻塞锁，原 TX 或 RX 在途、仍有待交付包或尚未完成归还时返回忙。没有第二个收包线程。
3. [站点](../tools/boot-menu/wifi/station-handoff.inc)须完成登记、看到有效 BSD 接口、当前地址、绑定代次与关联后，才能显式请求 `borrow`。移交时直接核对原调用 817 的有符号结果。常规 [linux64_net_recv](../source/xnulinux/xnu-patches/0002-linux64-host-devices.patch#L275) 会把错误和空队列都折成零，故这里单独检查，负数或未应答不会获得收包权。尚有旧包时先留在原 RX 缓冲，下次原线程交付一次；只有明确读空才签发序号。
4. `yw_transfer.lease` 只对这一轮借用有效。后续 `transmit`、`receive`、`renew`、`giveBack` 均校验队列所有者、接口代次、登记序号与借用序号。提供者应在一秒期限内主动续期，例如每 250 毫秒调用一次 `renew`。扫描、监听、收发本身不会续期。过期后需 `giveBack` 清除原引用，再重新申请。不得把借用序号复制到新登记的回调。
5. 主动归还、已观察到的关联丢失、撤销接口或关闭站点都会交还。互斥锁忙时主动归还可重试。强制关闭无法立即拿锁时，站点释放引用，不再续期。以太网线程或下一次网络操作依据 `mach_continuous_time` 独立发现到期。该期限无法抢占已经卡住的内核调用。
6. 原线程归还时丢弃前一所有者可能留下的包，每次最多 16 个。读空即可恢复。持续有包时以已核对的 FKI 队列上限 1024 个有效出队为界。负错误暂停到下一次轮询。这个数源自 [fki_mod.c](../source/xnulinux/fki-ko/fki_mod.c#L828) 和配套内核的 `drivers/fki/fki_main.c`，更换 FKI 时需重新核实。原路恢复前不发送以太网报文，晚到的其他单播地址也不会交给 `en0`。

### 离线复现

第一条是 CI 入口，使用系统 C/C++ 编译器和 pthread。后面的命令使用与 WIFI-4 相同的配套输入，另需 `patch` 与 `llvm-nm-21`。

```bash
python3 -B tests/test_fox_wifi.py RecoveryWifi.test_xnu0_handoff -v
E=out/rec-wifi-handoff
mkdir -p "$E/tmp"
TMPDIR="$PWD/$E/tmp" python3 -B tools/boot-menu/wifi/controller-abi.py --handoff \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/handoff.json" 2>"$E/handoff.log"
```

`handoff.json` 中 `transport.imports` 下的两个数组都应只有 `XnuEthernet.o`，`matching.IOResourceMatch` 为 `YudiXnu0Gate`。`handoff.log` 记录 arm64e 及原八个驱动，仍保留既有第 16 槽差异。一次性 KC 在核对后删除。[合成回放](../tests/fox_wifi_handoff.inc)直接运行交接状态和站点逻辑，以模拟 IOKit、可控时钟、真实互斥锁、两个线程和合成包验证抢占拒绝、空读错误、待交付包、续期、过期、旧回调、关闭及恢复。ASan 与 UBSan 均通过。

### 下一处缺口

本轮没有找到可核实的同版 Skywalk 包池生产者。未创建真实队列、未切换系统路由、未确认 DHCP 或实际休眠后的时钟和网络行为。`en0` 仍保持注册，借用期间发往它的报文可能丢弃。归还时的保守排空也可能丢弃刚到的新包。接实机前还需解决实际队列提供者及其回调寿命，核实系统链路选择、地址配置和原路恢复。不能把合成收发或一次性 KC 的构建成功计作设备已联网。

## WIFI-6　为一次性 KC 接入原生包池和队列

仅启用 `controller-abi.py --skywalk` 时，实验控制器会在 `IOResources` 匹配并启动站点后尝试注册网络接口。失败仍可使用扫描服务。请分别记录站点启动、接口注册、BSD 接口出现和链路关联。**目前已在配套 KC 上完成编译和链接，系统匹配和收发只在模型中执行。** 普通启动包、扫描诊断、`--interface` 和 `--handoff` 都不启用此提供者。

### 来源和限制

- [laobamac 的 itlwm 分支](https://github.com/laobamac/itlwm/blob/83c423ec5e9791d4f0a5a42cc97e98133642230a/LICENSE) 与 [AirportItlwm Tahoe](https://github.com/Youtubefan01/airportitlwmtahoe/blob/main/LICENSE) 的许可证均为 GPL v2。[后者面向 Intel 无线设备](https://github.com/Youtubefan01/airportitlwmtahoe)，其系统版本和平台无法证明 26B123 的 arm64e 布局。这次没有移植它们的代码或引入依赖。
- Apple 的 [DriverKit 包池](https://developer.apple.com/documentation/networkingdriverkit/iousernetworkpacketbufferpool)提供生命周期参考。内核侧按当前 KC 的符号和同版 XNU `bsd/skywalk/packet/os_packet.h` 核实参数。[构建检查](../tools/boot-menu/wifi/skywalk-abi.py)校验头文件摘要、池字段顺序、单片参数、无阻塞分配、包地址和偏移、队列继承关系、回执及描述大小。变更版本需重新核对，不能跨系统套用。[接口声明](../tools/boot-menu/wifi/skywalk-family.h)只用于传递参数和调用工厂，生产代码不构造这些私有类，也不读取对象内部字段。

### 收发和撤销

1. [站点提供者](../tools/boot-menu/wifi/skywalk-port.inc)调用系统 `initRegistrationInfo` 填写版本 1、304 字节的描述，填入当前会话的无线地址。TX 和 RX 各一个池，分别请求 256 个单片包，每片 2048 字节。TX 提交、TX 完成和 RX 完成队列各 64 项，按顺序加入站点工作循环，沿用 WIFI-4 的注册和 BSD 检查。创建失败按相反顺序撤销。容量是实验参数，未测真实内存开销。
2. 实验控制器匹配时自动登记。手动工厂路径由调用者以清零的 `yw_transfer` 和 `yw_io::provision` 发起登记。匹配后另一个清零请求可通过 `current` 取得本站点的登记凭据。已有借用者时拒绝返回。只有显式 `borrow` 才能从 `en0` 申请收发权。`current` 不会输出活动借用者的令牌。
3. TX 仅消费工作循环内、本池的单片帧。检查偏移、长度与源地址，再按已发送前缀返回个数。完成队列忙时保留最后一个包，仅重试完成回执。RX 一次 `pump` 最多读一个包。分配采用非阻塞路径，只有成功入队才交出所有权，空读、断线、长度设置或入队失败均归还本次分配。只处理标准以太帧，不支持多片、分段卸载或巨帧。
4. 登记后由调用者负责 `borrow`、`pump`、`renew`、`giveBack` 和 `unbind`，沿用 WIFI-5 的一秒过期保护。撤销先归还收发权并提交剩余完成回执，成功注销后才移除队列和释放池。完成队列或注销持续失败时保留对象并返回忙，调用者应在释放控制器前重试。强制停止仍失败时可能保留引用，尚无已验证的异步销毁保证。

### 离线复现和缺口

CI 只需第一条命令。配套验证另需 WIFI-5 的同版输入及工具，工作目录应为空。

```bash
python3 -B tests/test_fox_wifi.py RecoveryWifi.test_skywalk_provider -v
E=out/rec-wifi-skywalk-check
mkdir -p "$E/tmp"
TMPDIR="$PWD/$E/tmp" python3 -B tools/boot-menu/wifi/controller-abi.py --skywalk \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/provider.json" 2>"$E/provider.log"
```

`provider.json` 中 `skywalk.provider_imports` 列出站点对象的 9 个关键导入。`transport.imports` 中 816 和 817 的唯一调用者仍为 `XnuEthernet.o`。配套检查通过 arm64e 链接，保留八个原驱动入口、97 个预链接条目及已知第 16 槽差异。临时 KC 随检查结束删除。

[合成回放](../tests/fox_wifi_skywalk.inc)运行实际的提供者逻辑，用模拟的 IOKit 对象和合成帧覆盖 5 次工厂失败、3 次事件源失败、匹配登记和退回、断线、旧凭据及停止。两次发送最终收到两次完成回执。五次 RX 分配中一次交栈，其余四次归还。ASan 和 UBSan 均通过。

**下一步**需要把明确的链路选择和接收唤醒接到已有工作循环，提供持续收包和续期。当前没有周期性借用或自动接管。仍需确认系统是否异步创建 BSD 接口、真实回调是否在同一工作循环、队列激活和完成通知、原生菜单、地址分配、联网与 `en0` 恢复。上述编译与合成结果不能证明这些行为已在真机成立。

## WIFI-7　一次选择对应一次收发权

`--skywalk` 现在能在系统匹配的实验站点中，根据当次 `setWCL_ASSOCIATE` 请求启动自动收包。直接调用上一节手动工厂的开发者仍使用显式借用。构建参数、普通安装包和扫描诊断均不需要改动。**未部署到平板，尚不能据此判断系统菜单会出现或能上网。**

### 允许接管的条件

- [WCL 解析器](../tools/boot-menu/wifi/wcl-scan.h)只接受一个指定的开放网络目标。[会话](../tools/boot-menu/wifi/scan-slot.h)要求 SSID 和 BSSID 与本轮扫描的同一条记录一致。系统发来目标无法证明用户点击过，也可能来自系统自身。
- [恢复端](../tools/boot-menu/wifi/link.sh)只允许选用这次启动已明确授权的 `yudi-optin` 开放网络配置，核对配置、关联、租约、路由和 `xnu0`。没有授权的热点、加密热点、旧扫描和回执均不自动接管。这轮未提供新增授权界面，也未改变恢复端行为。已授权目标无需再为访客收发做第二次确认。
- [站点](../tools/boot-menu/wifi/station-probe.cpp)同时核对当次加入序号、启动标识、无线接口代次、队列登记序号、BSD 接口和当前关联。旧热点在目标加入前短暂断开时，站点还没有收包权。身份变化或加入完成时仍未关联都会拒绝。R2 状态不携带 BSSID，目标由同次 REC 回执约束。如果热点在回执之后无缝切换而身份及关联位都不变，现有状态无法发现。
- 最长 32 秒的加入授权按持续时钟计算，包含休眠。收到成功回执后最多再等一秒让 `en0` 原轮询交还空队列。等待期间不发布成功连接。启动后已关联、被动扫描和普通状态通知均不能单独触发接管。活动通路要求先撤销，再允许下一次选择，暂未实现无缝漫游。

### 工作循环及恢复边界

[收发回调](../tools/boot-menu/wifi/skywalk-workloop.inc)与扫描使用同一个 `IOWorkLoop`，单独用一个计时事件源，避免扫描或收包改变对方的到期时间。FKI 的 `fki_net_pending` 没有对应访客调用，当前 816 和 817 也没有就绪事件。这里沿用以太网的唤醒间隔，有包时等 1 毫秒，空闲时等 10 毫秒，每次最多处理 8 包。没有新增线程或常驻进程。尚需实测 CPU、排队和丢包。

- 约每 250 毫秒尝试续借一次，一秒过期。激活时收包权唯一。访客休眠超过期限后必须重新选择，不自动重借。
- [唯一收发者](../tools/boot-menu/wifi/net-handoff.inc)区分 817 明确返回零、负错误和未应答。连续 8 次未投递且发生非空错误、计时器失败、身份失效或关联丢失都将关闭本次通路。空队列本身不会触发撤销。
- `JOIN_ABORT` 取消当前访客请求并拒绝迟到回执，不能终止已经运行的恢复端选择脚本。`LEAVE_NETWORK` 撤销本地通路，恢复环境没有主动断开无线的调用，因此对物理离开返回 `kIOReturnUnsupported`。无线芯片可能保持关联。
- 停止续借后先交回原路，排空规则沿用 WIFI-5。完成回执或注销受阻时，在 5、10、20、40 和 80 毫秒后分别重试一次。耗尽后保留队列所有者，等待后续离开请求或服务停止，不会持续重试。若停止时仍失败，可能保留对象引用。原路可否真正恢复上网仍取决于宿主转发和访客地址、路由配置。

### 验收与下一步

`python3 -B tests/test_fox_wifi.py RecoveryWifi.test_skywalk_provider -v` 已包含[工作循环回放](../tests/fox_wifi_workloop.inc)。`RecoveryWifi.test_xnu0_handoff` 单独检查未启用 Skywalk 时的交还行为。配套 KC 复用 WIFI-6 的命令，换用新的输出目录。`provider.json` 应含 `station_handlers=7`、`station_unimplemented=194`，槽 603 和 612 分别为离开和取消加入。保留原 8 个驱动入口、97 个预链接条目和已知第 16 槽差异。816 和 817 的导入者仍只有 `XnuEthernet.o`。

离线模型覆盖旧热点切换间隙、原轮询占用时取消及延后成功、接收批量上限、扫描并发、跨一秒续借、暂停运行时钟后的迟到回执和过期、接收中断开、817 未应答、计时器失败、TX 完成阻塞、注销重试和服务停止。ASan 与 UBSan 回放均通过。

上机前仍需验证系统匹配及 BSD 异步创建时序、Skywalk 队列启用与真实回调、当前系统的选择请求及事件接收。后续要验证的是访客自身的 DHCP、DNS、默认路由、断网和恢复，不能以恢复环境取得地址代替访客联网。

## WIFI-8　按本次连接授权主动离网

只在独立的[离线补丁](../tools/boot-menu/wifi/leave.patch)中接入。默认无线、扫描诊断、上节的 `--skywalk` 源文件及已配对输出保持原样。**三端已交叉编译，主动离网行为只在模型中回放过。**

[REC 控制](../tools/boot-menu/wifi/leave-radio.inc)要求加入之前唯一匹配的 `yudi-optin` 开放配置处于禁用状态。REC 完成选择且本次加入回执获内核接收后，才记录撤销资格。按站点代次、当前地址、加入序号、配置 ID、SSID 和 BSSID 再次核对。预先已连接的热点不授予撤销资格。已观察到的切换或断线会撤销资格。

[访客](../tools/boot-menu/wifi/leave-guest.inc)收到 `LEAVE_NETWORK` 先停止续借并交还 `en0`。新操作复用原控制文件和访客调用，使用[独立的 48 字节请求](../tools/boot-menu/wifi/leave-slot.h)。REC 在原事件循环内仅对已确认的当前配置调用一次 `wpa_supplicant_disable_network`，没有全局断网或删除配置操作。重入、旧回执或重复轮询不会再次停用网络。只有 supplicant 确认离网、同一接口的有效 R2 状态已无关联及访客队列已撤销，返回值才为成功。处理期间返回忙，访客计时器每 100 毫秒检查，持续时钟上限三秒。旧端不支持时本地仍可交还，无法确认物理离开。加入尚未得到成功回执时只能撤销本地等待，恢复端脚本可能仍在运行。

**交还范围。** `en0` 恢复原收发权，不会自动重连此前的热点。未自动改变宿主已有地址、DNS 或路由配置。无法凭收包权恢复证明还能访问互联网。未验证真实 WCL 对忙返回值的处理、实际热点断开、路由更新或意外停机恢复。

### 复现

使用 WIFI-3 留存的 `STATION`、`MODULES` 和 `KERNEL_OUT` 构建目录。`STATION` 应含带 R2 的 WPA 源码、对象及 sysroot，`MODULES` 应为同次含 `build.*/xnulinux/xnu-ko` 的单一构建目录。采用 WIFI-6 同版 `KIT`、`STOCK_KC`、`DVM_TREE`、`NET_HEADERS`。以下命令仅用于新的 `out/` 目录，不能用来安装。

```bash
W=tools/boot-menu/wifi
E=out/rec-wifi-leave-check
mkdir -p "$E/tmp"
export TMPDIR="$PWD/$E/tmp"
python3 -B tests/test_fox_wifi_leave.py -v
YUDI_LEAVE_SANITIZE=1 python3 -B tests/test_fox_wifi_leave.py -v
python3 -B "$W/leave-stage.py" "$E/tree"
python3 -B "$E/tree/$W/controller-abi.py" --skywalk \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/provider.json" 2>"$E/provider.log"
python3 -B "$W/leave-pair.py" "$E/pair" "$E/tree" "$STATION" "$MODULES" "$KERNEL_OUT"
python3 -B "$W/leave-inspect.py" "$KIT/kernel" "$STOCK_KC" >"$E/registration.json"
```

[模型](../tests/fox_wifi_leave.inc)运行补丁后的原站点回调、内核票据状态与 REC 授权逻辑，替换真实设备读写及物理操作。覆盖预先已关联、重复或迟到应答、计时超限、代次变化、停用时重入和以太网归还。普通回放与 ASan、UBSan 通过。arm64e 访客 KC 保留原 8 个驱动入口，816 和 817 仍只有 `XnuEthernet.o` 一个导入者。AArch64 外部模块和恢复端 supplicant 已分别链接。

### 下一处注册边界

[配套检查](../tools/boot-menu/wifi/leave-inspect.py)确认 26B123 中存在 `deferBSDAttach(bool)`、`getBSDInterface() const`、`isEnabled()` 与 `setInterfaceEnable(bool)` 四个独立入口。[现有实现](../tools/boot-menu/wifi/wifi-interface.inc)在注册返回后同步检查 BSD 接口，未见接口立即撤销。尚无证据表明此次匹配一定异步或需要主动调用使能。下轮应分别处理注册接受、等待 BSD、启用及撤销，未就绪不得交接收包权。

## WIFI-9　等待 BSD 接口，服从系统启用状态

WIFI-8 的注册回调要求系统返回成功时就能立即读到 BSD 接口。延迟挂载会触发错误撤销。[独立补丁](../tools/boot-menu/wifi/attach.patch)处理这个时序窗口。**已用模型验证该问题和修复路径，未观察到真实平板采用何种挂载时序。**

- 系统接受注册后，[挂载检查](../tools/boot-menu/wifi/attach-port.inc)先核对当次登记序号、队列所有者、无线接口代次、地址和状态。BSD 尚未挂载或 R2 忙时，使用现有工作循环每 20 毫秒复查一次。持续时钟满两秒即撤销，休眠时间计入。扫描可继续运行，不会被挂载检查改期。
- 等待期间不借用 `en0`，新的加入请求返回忙。系统挂载后若 `isEnabled()` 仍为假，加入及借用返回未就绪。系统启用本身不会发起连接。必须再收到有效的 WCL 请求并通过 WIFI-7 的关联和收发检查。未添加主动使能调用。
- 挂载后接口消失、有效租约期间接口被禁用，或等待时无线代次改变，都会撤销该通路。原站点重建队列时放弃旧事件源，拒绝旧票据和迟到回调。重新登记前若仍看到旧 BSD 接口，会拒绝登记。本实验不保存系统的接口指针。
- 退出时继续沿用 WIFI-7 的有界重试及 WIFI-8 的物理离网资格检查。计时器分配失败且系统暂拒注销时保留队列所有者，待后续离开请求或停止时重试。系统一直不允许注销时仍可能保留引用。

### 离线复现

`attach-stage.py` 先生成 WIFI-8，再核对五项输入摘要后应用 WIFI-9。无需重编恢复端或外部模块。以下实验不修改普通安装包。

```bash
W=tools/boot-menu/wifi
E=out/rec-wifi-attach-check
mkdir -p "$E/tmp"
export TMPDIR="$PWD/$E/tmp"
python3 -B tests/test_fox_wifi_attach.py -v
YUDI_ATTACH_SANITIZE=1 python3 -B tests/test_fox_wifi_attach.py -v
python3 -B "$W/attach-stage.py" "$E/tree"
python3 -B "$E/tree/$W/controller-abi.py" --skywalk \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/provider.json" 2>"$E/provider.log"
```

[回放](../tests/fox_wifi_attach.inc)使用补丁后的站点回调和模拟的系统接口，覆盖挂载与扫描重叠、禁用、睡眠超时、移除、残留接口、旧回调或登记、计时器失败与停止，并复用 WIFI-8 离网验收。配套实验在 26B123 上核对只读 `isEnabled()` 的返回值和站点的实际导入，结果见 `skywalk.attachment`。挂载和系统启用都只是收发的先决条件。用户菜单显示、实际排队和访客联网仍待实机核验。

## WIFI-10　无线收发切换与 DHCP 租约

**只在独立实验中启用。** 此次改动处理了两个会妨碍原生入口联网的问题。常规安装的 KC、宿主和默认 DHCP 配置保持原样。

1. 配套 AArch64 libslirp 在同一进程中给 `en0` 分配 `192.168.77.2`，随后给无线接口分配 `.3`，和恢复端公布的 DNS 冲突。两个接口各用自己的 MAC，网卡接力时仍有两份租约。[宿主补丁](../tools/boot-menu/wifi/xnu-net-route.patch)将恢复环境的池移至 `.16–.31`，保留 `.1` 网关、`.3` DNS 和 `.4` 文件通道。不固定哪张卡取得哪一个地址。池仍只有 16 个槽位，未覆盖超过 16 个不同 MAC 长时间轮换。
2. 交接 816/817 时，旧版 `en0` 已经停止收发，但仍向系统报告链路在线。[访客补丁](../tools/boot-menu/wifi/route.patch)和[以太网补丁](../tools/boot-menu/wifi/route-carrier.patch)保留内建网卡的注册，由原以太网轮询线程在锁外调用 `setLinkStatus`。有效 WCL 加入回执、当前关联和启用状态都满足后，站点先预留独占权，沿同一个票据等待 `en0` 报告链路停止。等待期间禁止投递无线包，仍用原计时器，10 毫秒复查，持续时钟上限 1 秒。退出或租期失效先收回收发权，排空前一接口余包，再通知 `en0` 恢复。通知失败时撤销预留，最短间隔 250 毫秒重试恢复，恢复确认前不再出借。没有额外线程、第二个收包者或主动修改系统路由的脚本。

### 离线复现

以下命令使用 WIFI-8 的输入及 `qemu-aarch64-static`。普通队列回放不需要配套镜像。`STATION` 应含 `network/`、`link/` 和 `sys/`，按 `kit-network.sha256` 校验运行库。选择一个未使用的输出目录。

```bash
W=tools/boot-menu/wifi
E=out/rec-wifi-route-check
mkdir -p "$E/tmp"
export TMPDIR="$PWD/$E/tmp"
python3 -B tests/test_fox_wifi_route.py -v
python3 -B tests/test_fox_wifi_dhcp.py "$STATION" "$QEMU" --frames "$E/frames"
YUDI_ROUTE_FRAMES="$PWD/$E/frames" YUDI_ROUTE_SANITIZE=1 python3 -B tests/test_fox_wifi_route.py -v
python3 -B "$W/route-stage.py" "$E/tree"
python3 -B "$E/tree/$W/controller-abi.py" --skywalk \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" >"$E/provider.json" 2>"$E/provider.log"
```

[DHCP 用例](../tests/test_fox_wifi_dhcp.py)单独编译恢复端 `xnu-net`，取新旧源文件中实际配置段驱动同版 ARM64 libslirp，通过标准输入输出交换合成以太帧。检查第二个客户端地址、全部 16 个槽位、首个客户端重新取得原租约、旧 `.3` 和 `.4` 请求被拒绝、网关与 DNS。该用例不调用真实网卡、挂载和解析器设置。[队列回放](../tests/fox_wifi_route.inc)将同批无线 DISCOVER、REQUEST 和 OFFER、ACK 送入实际站点工作循环、TX 提交及 RX 完成逻辑。IOKit、系统队列、时钟和 816/817 端点仍为模拟。普通回放与 ASan、UBSan 均通过，覆盖通知迟到或失败、撤销、旧宿主拒绝离网、休眠和超时。实验 arm64e KC 保留原 8 个驱动入口，`transport.imports` 中仍仅有 `XnuEthernet.o` 导入原收发函数。沿用之前已记录的 SDK 虚表槽 16 差异。

恢复端构建时在临时副本对 `tools/installer/network/xnu_net.c` 应用 `xnu-net-route.patch`，使用 `-DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1`，运行参数为 `192.168.77.3 --rec-dns`。如叠加 FILE-6，先用文件通道的 `xnu-net-flow.patch` 再应用本补丁，传输前另须校验当前接口的有效租约。仅开启文件通道旧版固定 `.2` 规则不适用于新池。普通模式仍以 `.2` 起租。

**实机缺口**　真实菜单发出的选网请求、系统启用队列、`setLinkStatus` 返回后默认路由的选择、访客实际获取 DHCP 并解析域名、离网后的网络恢复均未验证。恢复 `en0` 的收发权不会替宿主连接到先前的热点。如果系统持续拒绝更新链路状态或底层收包接口持续出错，仍可能无法恢复。

## WIFI-11　带笔与键盘的独立访客候选

[配对构建器](../tools/boot-menu/wifi/route-guest.py)导出 `guest/kc.bin` 和 `guest/route.json` 两项私有产物。**仅供离线选装评估，未在平板上验收。** 默认 KC 和只扫描的候选保持原样。旧 `probe.json` 及 `YUDI_WLAN_SCAN` 等一次性扫描标识不能代替原生候选的身份检查。

- 固定现有 26B123 内核套件的 38 项输入、配套固件基准、`fki-loans-v1` 和已验收的独立笔与键盘构建证据。在 WIFI-10 投影上应用[增量补丁](../tools/boot-menu/wifi/route-guest.patch)，使用同一份 `XnuInput.o` 和 5 个已验证网络对象。继续用 `kc-build.py` 及 `verify-hosted-kc.py --fki-extents --fki-loans` 完成链接与检查。
- 保留 8 个自有驱动和 `XnuEthernet` 匹配项。对照独立输入 KC，83 项 fileset 只增加 `IO80211Family` 与 `corecapture`，不加载 AppleBCMWLANCore。其余 6 个驱动各段内容保持一致，比较排除共享的 `__LINKEDIT`。网络驱动增长使后面的 `XnuInput` 移位，代码和指针会重新定位。输入核对覆盖原对象哈希、键盘与笔源码、绑定证据、HID 描述符和常量。两次独立投影生成的 KC 和回执逐字节一致。
- 便携端 `verify(kernel, guest, pen)` 只读三个目录，成功返回回执，校验失败抛出异常。安装器的 `rec/` 树需同时含构建器、[版本锁](../tools/boot-menu/wifi/route-guest.lock.json)和 `source/xnulinux/kexts/XnuInput/` 下的 `XnuInput.cpp`、`XnuInput.json`、`YudiPenHID.h`、`YudiKeyboardHID.h`、`YudiPenWire.h`。不要求 SDK、LLVM 或可写源码树。版本锁应来自已核验安装器，不能从待验载荷生成。`baseline` 对应 `kernel/kernel.json` 中的 `result_sha256`。新增 `pair` 只绑定 `pen_kc`、`pen_object` 和 `input_build`，安装器仍需单独核对已绑定的恢复镜像、显示桥、协议和输入配置。
- 恢复使用原配套时须整体匹配宿主、无线控制、显示输入及原 KC，勿将实验件混入默认扫描包。未执行安装、升级、联网或无线操作。

### 第 16 槽核验

26B123 的 `IOService`、`IOEthernetController`、`IO80211Controller`、`IO80211InfraProtocol` 与 `IOHIDDevice` 的有效 `Dispatch(IORPC)` 入口都在 **第 12 槽**。按配套 XNU 的 `libkern/libkern/c++/OSMetaClass.h`，第 13 至 16 槽为 arm64 保留位。26B123 的上述网络与输入基类第 16 槽指向 `OSMetaClassBase::Dispatch`，在配套 `iokit/Kernel/IOUserServer.cpp` 返回 `kIOReturnUnsupported`。`IOService` 及 SDK 编译出的驱动指向 `_RESERVEDOSMetaClassBase3`，配套 `libkern/c++/OSMetaClass.cpp` 表明误调用该入口会触发内核恐慌。两者的行为有差异，不能承诺运行时安全。

构建时把原来略过的以太网和 HID 第 16 槽都纳入检查。要求四个派生类各只出现上述一个差异，并按本套件实际符号地址核对。再从链接后 KC 读取第 12、16 槽和相应的指针元数据，检查系统父类、三个网络对象和 HID 设备。保留原始诊断。未观察到真实菜单的调度，尚不能判断是否会进入保留位。

### 从主仓复现

`PEN` 指向同次独立输入配套目录，须有 `XnuInput.o`、`kc.bin` 和 `evidence.json`。其他构建输入沿用 WIFI-10。选择全新输出路径。

```bash
W=tools/boot-menu/wifi
G=out/rec-wifi-guest-check/guest
python3 -B "$W/route-guest.py" build "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$PEN" "$G"
python3 -B "$W/route-guest.py" verify "$KIT/kernel" "$G" "$PEN"
python3 -B tests/test_fox_wifi_guest.py "$KIT/kernel" "$G" "$PEN"
```

[便携回放](../tests/test_fox_wifi_guest.py)只复制上述 7 项公开输入。覆盖替换 KC、同时修改回执、混入旧扫描件、旧内核清单、错误输入对象与过期键盘头文件。没有在便携目录生成临时投影。实际开机、系统创建接口、启用队列、菜单选网及路由切换仍待实机确认。

## WIFI-13　错过首次无线地址时重试匹配

WIFI-11/12 已有主动匹配条件。`YudiXnu0Gate` 触发 `IOResources` 的 `YudiWifiAbi`，控制器启动后注册 `YudiStationProbe`，其中 `setWCL_SCAN_REQ` 和 `setWCL_ASSOCIATE` 分别提交扫描和加入请求。这些回调在离线模型中可达，尚无真实系统菜单到达回调的证据。

**开机断点。** [恢复端](../tools/boot-menu/wifi/auto.sh)会等待 wlan0 和 supplicant 就绪，接着等待访客网络。首次 `yw_tick` 可以早于模块设备出现，[上报循环](../tools/boot-menu/wifi/scan-run.inc)此后每 500 毫秒才重试。WIFI-10 在以太网线程创建时立即发布一次 `YudiXnu0Gate`。若 [控制器入口](../tools/boot-menu/wifi/controller-probe.cpp)在有效 R2 地址之前执行，就会直接返回失败。后续其他系统资源发布也可能触发重试，但原实现没有保证。另一个断点是无线进程重启后即便地址没变，代次仍可变化，原站点会持续拒绝新请求。

**隔离实验。** [增量补丁](../tools/boot-menu/wifi/resume/resume-match.patch)和[轮询接入](../tools/boot-menu/wifi/resume/resume-ethernet.patch)复用原以太网线程，保留内建网卡与 `IOTimeSync` 匹配。现有 WIFI-11 候选、版本锁、宿主、通信结构和默认安装均未改动。

- [匹配逻辑](../tools/boot-menu/wifi/resume/resume-match.inc)只在当前 R2 身份和无线电有效时发布原资源。每个待匹配代次最多连续发布 4 次，重试间隔为 250、500、1000 毫秒。若始终无法启动，等待新代次。无地址时继续原以太网收发，不停机等待。稳定状态每两秒核对一次。
- 已匹配的控制器仅在成功启动后记录一次身份。发现新代次或地址时，必须连续读到两次相同的有效新身份，且资源仍属当前以太网，才能请求终止自己匹配的旧控制器。两次读取不保证来自不同心跳。忙、无地址、其他驱动或手动实例均不会触发终止。终止被持续拒绝时不会再启动第二个实例。真实终止和重新匹配的异步时序还需实机验证。
- 原站点撤销活动扫描、交还收发权，旧票据和应答不得跨代复用。新匹配本身不授予热点权限、不主动连接，不把宿主已有连接视作本次授权。身份一直缺失时旧服务可能仍注册，但查询和借用要通过已有的当前身份检查。

### 离线复现与范围

`PEN` 和内核输入沿用 WIFI-11。脚本只生成诊断回执，临时链接产物随工作目录清理，不写入旧配套。

```bash
W=tools/boot-menu/wifi
python3 -B tests/test_fox_wifi_resume.py -v
YUDI_RESUME_SANITIZE=1 python3 -B tests/test_fox_wifi_resume.py -v
python3 -B "$W/resume/stage.py" out/rec-wifi-resume-check/provider.json \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$PEN"
```

[合成回放](../tests/fox_wifi_resume.inc)使用补丁后的实际控制器、站点、命令和收发所有权逻辑，模拟 IOResources、系统调度、无线状态与协议应答。普通回放覆盖首次匹配失败、重试成功、扫描、拒绝无授权关联、代次变化、撤销待处理扫描、终止被拒绝、重试上限、外部实例和退出。ASan、UBSan 回放另覆盖持有活动收发权时重启、恢复原以太网和拒绝旧成功回执。arm64e 诊断链接保留原 8 个驱动、配套输入对象、四类虚表和指针校验，沿用 WIFI-11 已知第 16 槽差异。未启动新 KC 或连接实际网络。

### 从先前的手工授权过渡到本机选择

WIFI-13 及之前的版本依赖 `link.sh allow-open` 创建的禁用配置。WIFI-14 加入续租，WIFI-15 锁定访客驱动，WIFI-16 接入[橙狐本机授权](REC-WIFI-MENU.md)。扫描本身不授予连接权限。原有手工配置仍按原规则使用。实机还要核实菜单请求、主机与访客分别获得的租约、DNS、离网和再次连接。

## WIFI-14　保持 REC 上行续租，按本次加入释放地址

**已进入本地 `route-v2` 候选，未装机。** 这里处理的是 REC 的 `wlan0` 租约。WIFI-10 给访客分配的 `192.168.77.16–31` 地址和文件通道没有变化。原配套 BusyBox 1.36.1 的内置帮助确认 `-q` 获租后退出。原版 [选网脚本](../tools/boot-menu/wifi/link.sh) 带这个参数，故同一客户端无法持续续租。原版 [启动脚本](../tools/boot-menu/wifi/auto.sh) 在已有 `lease` 且站点未关联时拒绝启动。这是源码中的可达路径，尚无实机复现记录。

[实验补丁](../tools/boot-menu/wifi/lease/lease.patch) 只改临时副本，运行仍需同一代次的无线接口、现有授权配置和匹配的加入请求。未增加开机自动连接，未实现上一节提议的本机授权界面。

1. 站点先取得本次选网子进程的 pidfd，再允许它选择网络。选网完成后，同一个进程用 `exec` 切换至 `udhcpc -f -n`。原有 WPA 工作循环每 500 毫秒检查一次进程和租约。首次取得关联与匹配的有效租约才允许回报成功，最多等 28 秒。
2. [租约钩子](../tools/boot-menu/wifi/lease/hook.sh) 将本次加入、子进程号与启动时间、接口编号与地址、配置编号和目标绑定。加地址前先登记，验证带标签的唯一 IPv4 地址、网关及独立解析文件后才发布 `lease.ready`。原 `lease` 仍为三列。相同租约续期只原子更新截止时间。`/proc/uptime` 和 `CLOCK_BOOTTIME` 均计入休眠。地址或网关变化时重新核对归属后换租，交接中缺失有效标记会终止此次连接。
3. [站点生命周期](../tools/boot-menu/wifi/lease/supervisor.inc) 处理到期、关联丢失、站点代次变化、子进程退出和显式离网。只通过本次握有的 pidfd 通知子进程，绝不按磁盘记录中的 PID 发信号。正常离网要等实际断开和租约清理成功才回报，清理最多尝试三次。正常退出时另触发一次受锁保护的异步清理。父进程意外消失时依赖 `PR_SET_PDEATHSIG`，下次启动在 `link.sh ready` 前再检查孤立记录。
4. 恢复只接受本次 REC 内留下的受管记录。进程消失或 PID 已复用才回收旧状态。原地址标签或唯一默认路由不匹配、解析文件被替换、存在旧版无归属记录、进程身份无法核实等情况均不强行接管。接口已更换时不动新接口的地址和路由。保留无法确认归属的状态可能仍会阻止下次启动。不会删除未知 WPA 控制套接字，不会编辑 Android 的 DNS。

### 离线复现

`STATION` 为 WIFI-8 使用的同版 WPA 源码和交叉构建工作目录，包含 `wpa/wpa_supplicant`、`sys`、`link`、`network`。先由 [投影脚本](../tools/boot-menu/wifi/lease/stage.py) 校验 WIFI-10 投影与 [输入摘要](../tools/boot-menu/wifi/lease/base.json)，只在临时目录重编 `main.o` 并链接 AArch64 站点。指定未存在的回执文件。实验未改默认运行包。

```bash
python3 -B tests/test_fox_wifi_lease.py -v
python3 -B tools/boot-menu/wifi/lease/stage.py "$STATION" out/rec-wifi-lease-check/producer.json
```

[脚本回放](../tests/test_fox_wifi_lease.py) 使用私有临时目录模拟进程表、接口、路由、解析器和站点。9 项覆盖续期和换租、掉线、迟到回调、进程重启、PID 复用、半途安装失败、旧版与手动配置、接口替换和额外地址。[C 回放](../tests/fox_wifi_lease.c) 直接包含实验投影的工作循环逻辑和离网处理，替换时钟、文件、进程及信号调用，验证休眠跨过截止时间、旧回包、离网清理顺序和重试上限。

实机还需验证恢复环境的 pidfd 权限、BusyBox 回调传入的父 PID 和环境变量、地址标签与路由输出、控制套接字残留、真实续租及断线。手动变更网络与清理动作同时发生时没有跨进程的内核事务保证。未验证访客菜单、互联网连通或 DHCP 服务器是否收到 RELEASE。

## WIFI-15　导出延迟匹配的访客 KC

[构建器](../tools/boot-menu/wifi/route-guest.py)现可用 `--variant wifi15` 将 WIFI-13 的延迟匹配代码链接进可供**离线选装**的 arm64e KC。默认仍为 WIFI-11。只改访客网络驱动的两个对象，不改变菜单授权或 REC 站点行为。主机运行件和访客 KC 还须由安装器分别绑定。

| 构建及验证选择 | 匹配方式 | [版本锁](../tools/boot-menu/wifi/route-guest.lock.json) | KC SHA-256 前 12 位 |
|---|---|---|---|
| `wifi11` 或省略 | 启动时发布一次 | 顶层摘要 | `caeba374b0e9` |
| `wifi15` | R2 站点就绪后发布，代次变化时有界重试 | `wifi15` 子项 | `2f85b56e2452` |

两个版本均输出 `guest/kc.bin` 和 `guest/route.json`。调用方依据已核验安装器的策略显式传入 `verify(kernel, guest, pen, variant='wifi15')`。不接受 `auto`，不会由待验载荷决定版本。便携端需要的文件与 WIFI-11 相同。构建时另需 `resume/` 中原有的投影脚本、两个补丁、头文件和实现。新锁校验 43 项输入的汇总摘要，在编译前检查一次，链接后再核对输入。验证时读取锁定回执中的来源表，无需 SDK。

沿用 WIFI-11 的输入，`G11` 指原版路由候选目录，`G15` 必须是源码树 `out/` 下尚未存在的目录。

```bash
W=tools/boot-menu/wifi
G15=out/rec-wifi-return-check/guest
python3 -B "$W/route-guest.py" build --variant wifi15 \
  "$KIT/kernel" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" "$PEN" "$G15"
python3 -B "$W/route-guest.py" verify --variant wifi15 "$KIT/kernel" "$G15" "$PEN"
python3 -B tests/test_fox_wifi_return.py "$KIT/kernel" "$G11" "$G15" "$PEN"
```

本轮先按 WIFI-13 诊断结果锁定预期摘要，再从同版输入实际编译、链接和校验。生成的 KC 与诊断版逐字节摘要一致。保留 83 个文件集条目、8 个驱动、键盘和手写笔输入、前六个自有驱动的代码段及原有第 12/16 槽检查。五个网络对象中仅 `XnuEthernet.o` 和 `controller-probe.o` 改变，816/817 仍只有 `XnuEthernet.o` 一个导入者。

[便携回放](../tests/test_fox_wifi_return.py)通过两种选择，另拒绝 10 项错误输入，包括未显式选择、二进制与回执互换、来源错版和缺锁。尚未在设备上确认第 16 槽运行行为、系统菜单注册、无线选择、DHCP 或实际联网。

## WIFI-16　站点只接受一次本机选择

[站点投影](../tools/boot-menu/wifi/approve/producer/stage.py)在 WIFI-14 的临时源码上执行 `apply(folder)`。它校验三项原始摘要，只将[授权逻辑](../tools/boot-menu/wifi/approve/producer/permit.inc)和[事件处理补丁](../tools/boot-menu/wifi/approve/producer/permit.patch)写入该副本的 `scan-run.inc`。继续用 `lease/stage.py` 的 `compile_station(work, station, folder)` 构建。没有新增服务。普通站点与原来的手动授权流程保持独立。

- 菜单将本次明确确认的目标原子写入 `/tmp/yudi-wifi/allow-once`，保持对原文件的独占锁。只接受 root 所有的 0700 目录与 root 所有的 0600 普通单链接文件。内容为单行 `YWA1 boot_uuid issued expires ifindex mac12 bssid12 ssid_hex`。使用 Linux 启动 UUID、含休眠时间的开机秒数和小写十六进制，申请有效期不超过 300 秒。
- 站点首次成功发布有效 R2 地址时，原子取走并解除文件路径。无文件或无效申请均不重试本次启动。认领时校验开机身份、时间、接口索引与地址，并绑定 XNU 启动号和站点代次。菜单需继续持有原始文件描述符。菜单释放锁、接口代次变化或卸载无线通道后，旧授权失效。下一次 XNU 启动只接受新投放的选择。
- 认领不会连接。需要一次发布成功、无跳过记录的完整扫描和紧接的 WCL 加入请求。30 秒内，目标 BSSID 唯一、原始 SSID 相同、扫描更新序号仍为最新，且无加密或不支持的安全标志。只在首次加入请求创建禁用、临时、锁定目标的 `yudi-optin` 配置。目标变化、菜单退出或请求失败均不允许重放。后续选择和 DHCP 沿用 WIFI-14。仅删除本次创建的临时配置，原来独立配置的网络保留。
- 在 WPA 工作循环内处理失败、离网和站点退出。真实设备仍要验证回调顺序、网络驱动、扫描记录、系统菜单是否发出匹配请求和断线重连行为。文件锁表示合作进程持有原文件，不能保证对端身份，仍依靠受保护的目录、运行件和恢复环境。开放网络的 SSID 与 BSSID 不能证明热点可信。未实现加密网络凭据传输。

### 离线复现

沿用 WIFI-14 的 `STATION`，回执指定为 `out/rec-wifi-permit/` 下未存在的文件。

```bash
python3 -B tests/test_fox_wifi_permit.py --station "$STATION" \
  --receipt out/rec-wifi-permit/check.json
```

不带参数只回放。`--menu-only` 仅做跨进程菜单回放。[回放入口](../tests/test_fox_wifi_permit.py)会在私有临时目录运行[菜单写入端](../tests/fox_wifi_choice.cpp)和[站点回放](../tests/fox_wifi_permit.c)，真实使用独立打开的文件描述符、文件锁及生产者授权代码。无线站点、时钟、扫描结果和 WPA 配置对象均为合成数据。已验证持续持锁、认领后撤销、同名不同目标、过期、旧启动、换接口、扫描不完整、旧请求、离网、原有手动授权以及同一恢复环境切换启动号。另已链接 AArch64 的 WPA 生产者并核对符号。没有运行真实无线命令或接入设备。

## WIFI-17　不同接入点的请求不会花掉本次选择

[访客关联解析](../tools/boot-menu/wifi/wcl-scan.h)在开放网络的单一候选中提取 SSID 原始字节和 BSSID。[请求](../tools/boot-menu/wifi/scan-client.c)经[共享槽](../tools/boot-menu/wifi/scan-slot.h)到达站点时，不携带能证明是手动点击的字段。已有证据只能确认本项目传递的内容。不能由此断言 macOS 中手选和自动加入的原始请求相同，也不能把下一个 JOIN 一律当作人在点击。

旧逻辑会在检查目标前消费授权，连同名但地址不同的请求也会使用户必须重启。现在只有合法而且扫描仍有效的其他 BSSID 请求能保留原授权。它自己收到失败，本次扫描失效，不能借用独立配置，也不能使用旧结果重试。原来的时限和文件锁不变。同一 BSSID 改名、过期、无线接口被替换、扫描记录失效、申请丢失或原目标首次尝试后仍会撤销。没有扩大到其他热点。对于已经在平板明确批准的目标，现有接口仍不能排除系统自行请求加入。

在主仓运行 `python3 -IB tests/test_fox_wifi_permit.py`。回放将实际解析器、扫描迭代器、请求槽与站点逻辑连在一起，使用两个合成的同名接入点。错误地址被拒绝，旧请求失效，重新扫描后正确目标才可创建一次临时配置。回放在 DHCP 前结束，未模拟关联成功。下一次实机需区分菜单主动选择前后实际发出的请求，并核对地址、网关、DNS 和应用联网。不要记录密码或原始请求内容。
