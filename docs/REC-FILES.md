# 独立启动时交换文件

**目前只通过了离线传输用例。** 系统里还没有可点开的共享目录。请不要用个人文档、系统盘或安装盘试验。

## 从用户操作出发

目标是把自己选中的几份文件送进访达，编辑后取回一份新副本。平板没有连 Wi-Fi、电脑识别不到 ADB 时也应可用。读写范围应只限于用户确认的项目，保留原件。取消、会话结束或存储空间不足时，另一端应能判断这份文件未传完。

当前有三个限制。

* [启动脚本](../tools/device-launch/boot-probe.sh)给 `hostdisk` 绑定只读安装载荷。[新盘安装器](../tools/gpu-native/launch/first-install.py)从 `/dev/rmd0` 读取、检查补齐块并验证归档，随后由[驱动安装器](../tools/gpu-native/launch/install-metal.sh)核对签名与安装结果。访达不能浏览这个块设备，保持只读。
* 橙狐的现有 MTP 面向已挂载媒体目录。固定设备树的 `init.recovery.qcom.rc` 同时启动 ADB。[空闲省电修改](../tools/boot-menu/idle-mtp.patch)还可能在独立会话期间暂停无缆 MTP。不能假定 USB 一直在线，或自动开放整个用户目录。优先考虑 Android 文件管理器预先选中的副本和可移除介质。设备树有 `/usb_otg` 入口，实机读写仍待验。
* [无线启动](../tools/boot-menu/wifi/auto.sh)当前先等站点进程。[访客网络](../tools/boot-menu/wifi/guest.sh)已支持无租约待机，持有唯一的 `guest.lock`。[网络进程](../tools/installer/network/xnu_net.c)在待机时只收 DHCP 和 ARP，降权后无法访问无线私有目录。

## 已证实的部分

实验复用安装包内的 ARM64 libslirp 4.7.0 及已有网络轮询和计时函数。虚拟机一侧由脚本模拟以太网，宿主一侧用临时私有目录里的 Unix 域套接字。没有打开网卡、挂载磁盘、对外监听或修改访客。实验使用 `restricted=1` 和 `disable_host_loopback=true`。通过 `slirp_add_unix` 指定一个仅供当前实验的地址。网络程序的正式入口和安装包均未启用它。

[用例](../tests/test_fox_file_link.py)检查 DHCP、ARP、TCP 建连、中文与二进制内容、分段、回传及关闭。模拟访客地址为 `192.168.77.2`，接收端为 `192.168.77.4:8080`。假地址、错误端口、分片和截断不应进入文件通道。向外部测试地址的请求在断网模式下被拦住，没有发出。两方向分别通过 65,562 和 65,588 字节，逐字节核对。

**一项重要限制**　撤销转发登记后，已经建立的连接仍能送来延迟数据。用例在保持连接打开时继续从两侧写入，确认[收发检查](../tools/installer/network/rec-files.h)拦住这两次写入。真实退出时还须取消已有任务、关闭文件和套接字，回收本次的连接状态后才可重新授权。

## 如何复现

在 Linux ARM64 上安装 libslirp 开发文件、C 编译器和 Python 3。在仓库根执行以下命令。临时程序不会打进启动包。B13 loans 工作流也把此检查放在 ARM64 网络任务中。

```bash
mkdir -p out/rec-files
cc -O2 -Wall -Wextra -Wno-unused-parameter -Werror tests/fox_files_link.c -lslirp -o out/rec-files/link
YUDI_FILES_FIXTURE="$PWD/out/rec-files/link" python3 -B tests/test_fox_file_link.py -v
```

在 x86_64 Linux 可用[无线源码构建](DUAL-BOOT-STUDY.md#从源码复现无线实验)留下的头文件和链接目录运行 ARM64 程序。将 `S` 设为本次 WPA 编译目录，`KIT` 指向同一批次的可信安装包。确认 `QEMU_AARCH64` 指向可执行文件，看到 `OK` 且没有跳过用例。

```bash
set -eu
S=out/rec-scan/station
mkdir -p out/rec-files
export YUDI_RADIO_LIBS="$KIT/rec-radio/station/run"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
export YUDI_FILES_FIXTURE="$PWD/out/rec-files/link-arm64"
(cd "$YUDI_RADIO_LIBS" && sha256sum --strict --quiet -c ../RUN.sha256)
aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Wno-unused-parameter -Werror \
  -I"$S/sys/usr/include" tests/fox_files_link.c -L"$S/link" -Wl,-rpath-link,"$YUDI_RADIO_LIBS" \
  "$YUDI_RADIO_LIBS/libslirp.so.0" -o "$YUDI_FILES_FIXTURE"
python3 -B tests/test_fox_file_link.py -v
```

## 接入前还要解决什么

1. 复用同一 `xnu0` 进程，把待机和外网关联分开。测试没有无线驱动、无热点、恢复外网、切换热点和会话退出。不得开启第二个 DHCP 服务或放宽外网访问。
2. 用户在两端明确选择本次收发，限定一份文件和有效期。仅传预打开的文件或已选副本，拒绝外部指定宿主路径。不把目录和会话凭据写入日志。验证拒绝、过期、取消及旧连接无法再次使用。
3. 使用私有暂存和无覆盖发布。模拟存储不足、掉线、重名、同步失败，核对内容与落盘再显示成功。验证正常关机后可取回文件。多文件、真实 Finder 操作与硬件传输性能尚未验证。

## FILE-4 单文件收发候选

这一步已用 ARM64 宿主工具和访客脚本在私有 Unix 套接字上双向传输合成文件。**尚未接入默认启动、橙狐文件选择界面或访达。** 现有网络测试和这次文件测试分别验证了传输与收发两段，仍需把它们连起来。

每次只允许一份普通文件，最多 64 MiB，可为空。大小上限和 90 秒时限是这个实验的选择。接收方自行选择新名称。协议不发送原文件名、目录、用户身份或可执行命令。重名时请选择新名称，失败时先检查目标。未确认有可能表示文件已经完整发布但回执丢失，不要自动重发。

### 两端接口

[宿主工具](../tools/boot-menu/files/exchange.c)只监听工作目录里的 `selected.sock`。会话所有者需在用户挑选文件并确认后，给降权到与 `xnu-net` 相同 UID 的子进程分配全新的 0700 私有工作目录。不要让网络进程读取源目录。可按下表从菜单传入已经选定的描述符。

| 操作 | 宿主进程 | 文件描述符 3 | 私有控制管道 stdin 首行 |
| --- | --- | --- | --- |
| 导入 macOS | `yudi-exchange send 90` | 已打开的普通文件 | `ALLOW` |
| 从 macOS 导出 | `yudi-exchange receive 90` | 同 UID、0700 的私有输出目录 | `ALLOW 新文件名` |

也可以显式追加 `--path`，让首行变为 `ALLOW 选中的绝对路径`，不传文件描述符 3。辅助程序逐级打开目录，拒绝符号链接、特殊文件、含歧义的路径和有多个硬链接的源文件。禁止直接把设备存储根目录交给它。导出应先写入私有输出目录，再由文件管理器让用户选择取走的副本。未支持直接向不允许硬链接的 FAT 介质发布。

- 文件描述符 4 是一次性授权回传管道。工具就绪后写一行 16 位随机十六进制码，随后关闭此管道。只允许向当前操作者显示，不写入日志、命令参数或文件。保持 stdin 开启，关闭或追加任何字节均撤销授权。时限从进程开始计，包含选取操作。取消、超时和退出都不应重新开放旧连接。
- 宿主只接受一次同 UID 连接，第一次接受后立即移除套接字路径。路径消失只表示连接已被领取。授权撤销时需要同时丢弃既有双向流量并关闭会话。正常结束时应让最后的回执传递完毕，才能关闭转发。不要仅靠套接字文件存在与否判断。
- 访客入口是普通控制台用户运行的 [choose.pl](../tools/boot-menu/files/choose.pl)。`/usr/bin/perl choose.pl receive --channel-fd` 选择保存副本的位置，`send` 选择要导出的文件。随后使用系统弹窗输入本次授权码，取消时关闭已领取的连接。终端和通知仅报告状态。脚本需要系统 Perl、`Digest::SHA`、`IO::Handle` 与 `osascript`。macOS 实机上的工具可用性及实际弹窗仍待核验。
- `--channel-fd` 需要上级提供已核实、已连接的双向文件描述符 3。只接受私有 Unix 通道或本机虚拟地址 `192.168.77.2` 到 `192.168.77.4:8080` 的既有连接。地址检查不能代替所有者授权。`--private-socket` 可在同 UID 的本机私有工作目录连接单次工具。脚本不自行拨号，不使用代理或外部监听。

### 传输和落盘

双方使用固定的 HTTP/1.1 子集，单次 `GET` 或 `PUT /v1/file`。授权码在 `Authorization` 中传送。接收端检查声明长度、SHA-256、完整结束和暂存文件的回读摘要。发送端写完后半关闭写方向。需继续验证真实虚拟网络能否把这一边界送到 Unix 套接字且保留反向回执。

接收端在目标目录独占创建随机临时文件，文件同步并校验后，以硬链接创建全新名称，再移除临时名并同步目录。未发布前的失败只清理本次文件。目录同步或回执失败时保留已发布文件，避免误删。强制断电仍可能留下未发布的隐藏临时文件。同步本身若因设备 I/O 卡住，会在系统调用返回后再次检查撤销和时限。

宿主退出码 0 表示发出内容或完成接收，1 表示未确认，2 表示调用条件不符，3 表示已发布但同步或确认存在不确定性。导入方向的 `FILE4 sent` 只表示已传送，以访客本地完成同步后的 `confirmed` 为准。导出方向须等宿主确认同步并归还匹配的摘要才显示成功。

### 单独复现

准备 Linux C 编译器、OpenSSL 开发头、Perl、Python 3。ARM64 交叉编译沿用同版无线构建的 `STATION` 目录，内含 `sys/`、`link/` 和 `run/`。构建只生成单次工具。ARM64 运行复用该目录的动态加载器、libc 和 libcrypto。

```sh
B=out/rec-files-user-example
mkdir "$B"
bash tools/boot-menu/files/build.sh "$STATION" "$B/arm"
export YUDI_EXCHANGE_ARM64="$PWD/$B/arm/yudi-exchange"
export YUDI_RADIO_LIBS="$(realpath "$STATION/run")"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
python3 -B tests/test_fox_file_once.py -v
```

[单次收发回放](../tests/test_fox_file_once.py)只创建私有 Unix 连接和临时合成文件。它替换文件选择弹窗，保留访客收发逻辑。覆盖双向内容、空文件、授权后源文件发生变化、未授权、取消、过期、截断、校验失败、重名和链接、空间耗尽、文件及目录同步失败。未设置 `YUDI_EXCHANGE_ARM64` 时只跳过 ARM64 联合用例。未使用真实用户文件，也没有连接设备。

## FILE-5 单次传输与网络主循环联调

**文件助手与虚拟网络已在离线环境接通。** 两个方向都经过同一个 REC 网络轮询、ARM64 libslirp 和 ARM64 文件助手。访客侧复用 Perl 收发逻辑，模拟文件对话框和以太网对端。没有接触真实文件、网卡、访达或设备。系统启动时不会开启此功能。

[实验补丁](../tools/boot-menu/files/xnu-net-flow.patch)只在构建临时目录内应用。它给原来的 `xnu-net` 增加一个显式入口 `xnu-net-flow 192.168.77.3 --rec-dns --file-flow`。当前无线镜像和已配对的 `xnu_net.c` 保持原样。切勿并排运行两个网络进程或直接替换安装包内的二进制。将来启用需把新来源与产物重新配对。

### 谁能授权

授权来自本地会话所有者。只有用户选好一份文件并确认后，它才启动上节的 `yudi-exchange`，用户在访客端再次选择操作并输入一次性码。实验用[回放](../tests/test_fox_file_flow.py)模拟所有者。正式菜单仍需实现这部分。授权码不进入网络控制记录。访客发来的包没有授予权限的能力。

1. 所有者为本次网络进程新建空的私有目录，权限 0700，属主为降权后的网络 UID。给网络进程继承描述符 3 和 4，分别是 `AF_UNIX SOCK_SEQPACKET` 控制对端和该目录。文件助手在同一私有目录启动，两进程的描述符编号各自独立。选中的文件和接收目录放在工作目录以外，只交给助手。一次只允许一个助手。
2. 给助手传 `ALLOW`，收到就绪码后才能发 `G`。首次授权前 `S` 查询编号为零。所有者每次等待回复后再发下一条记录。请求是网络字节序 `!cIQ`，依次为操作字母、本次 32 位编号、64 位截止时间。回复 `!cBI` 包含操作字母、状态、当前编号。详见[控制端](../tools/boot-menu/files/owner.h)。
3. `G` 使用严格递增的非零编号和绝对 `CLOCK_BOOTTIME` 毫秒截止时间，最长 90 秒，不能晚于助手自己的时限。其余操作沿用本次编号，时间填零。`S` 查询，`D` 表示本地助手已成功结束，`X` 撤销。状态值 0 到 6 分别为空闲、等待握手、已接通、等待最后确认、传输已确认、已撤销、失败。传输确认只覆盖助手和 TCP，导入文件是否落盘仍看访客端的 `confirmed`。
4. 助手返回 0 后发 `D`。即使助手已退出，也要保留控制连接，等 `S` 返回 4 才结束本次传输。超时、取消或助手失败时发 `X`，关闭助手 stdin，并等撤销回复和子进程退出后再开始下一份。若已经发布但确认丢失，保留文件并让用户检查。异常丢失控制连接会禁用本次网络进程的文件授权，保留本地 DHCP。所有者须确保没有其他进程继承助手 stdin 的写端。
5. 网络进程退出时撤销当前传输、关闭控制端、调用 `slirp_cleanup` 释放映射和剩余 TCP 状态。所有者另行关闭助手 stdin，回收两个子进程，确认私有目录为空后再移除。不要根据固定路径递归清理。

### 如何处理延迟包

[收发状态](../tools/boot-menu/files/flow.h)在两方向保留 `192.168.77.4:8080`。每次只接纳访客 `192.168.77.2` 的一个源端口。端口在本次网络进程中不再复用，旧端口的重试也会被拦截。遇到端口复用时需换新连接。撤销立即关闭过滤许可，旧 TCP 内部状态仍由 libslirp 超时或进程退出时回收。

libslirp 4.7.0 收到握手 ACK 才连接 Unix 端点。曾经仅收到 SYN 就上报已接通，若助手此时退出，会向访客过早回复空的 FIN+ACK。现在会校验握手序号及授权时记录的套接字身份，把 ACK 送入协议栈后才上报已接通。两方向均等待请求半关闭，确认最后的 FIN 已送出，且有效 ACK 已交给协议栈，才允许正常完成。丢失控制通道、时限到期或撤销都会阻止旧连接继续访问。

### 构建和回放

沿用前一节的 `STATION`。额外需要 `patch`、交叉工具链和匹配的 `RUN.sha256`。[构建脚本](../tools/boot-menu/files/build-flow.sh)检查无线输入后生成实验程序 `xnu-net-flow`、隔离测试入口 `flow` 及文件助手。以下命令只运行[隔离入口](../tests/fox_files_flow.c)，使用私有 Unix 套接字对和 `restricted=1`。测试入口不会打开 `xnu0`，也不会启动无线服务。

```bash
set -eu
B=out/rec-files-flow-example
bash tools/boot-menu/files/build-flow.sh "$STATION" "$B"
export YUDI_RADIO_LIBS="$(realpath "$STATION/run")"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
export YUDI_FLOW_FIXTURE="$PWD/$B/flow"
export YUDI_EXCHANGE_ARM64="$PWD/$B/helper/yudi-exchange"
python3 -B tests/test_fox_file_flow.py -v
```

本轮 7 项通过，未跳过。导入 74,263 字节，模拟编辑后导出 74,286 字节，逐字节核对原件和新副本。覆盖最终 ACK 损坏、撤销再授权、延迟包、超时、助手或所有者在握手期间退出、接通后失联、本地 DHCP 连续响应和异常 GET 正文。还需验证实机双端选择、macOS 真实 TCP 栈与网卡校验和、休眠唤醒、无线切换和关机后的文件持久性。

## FILE-6 访客选择和直连

**已做出访客入口，未随镜像默认安装。** 这一步让普通用户选一份文档，访客自己连接本机文件通道。无需向脚本传入已经接好的文件描述符。平板端的选择菜单和授权控制器仍由实验回放模拟，现有发行版不能直接完成交换。

### 用户操作

在配套实验环境中，将 [Exchange.command](../tools/boot-menu/files/Exchange.command) 和 [choose.pl](../tools/boot-menu/files/choose.pl) 放在同一个受信目录，保留前者的可执行权限。仅当前 macOS 登录用户可用。

1. 在平板端选定本次允许发送的文件或接收新副本的位置，确认单次授权。保留显示的 16 位码。宿主需要使用 FILE-5 的会话控制和文件助手。
2. 在访达双击 `Exchange.command`，选“接收副本”并指定一个未使用的文件名，或选“发送副本”并选一份普通文件。
3. 在隐藏输入框填入本次授权码并确认。收到成功通知后检查副本。已有同名文件不会被替换。若提示未确认，先检查接收方有没有完整副本，再决定是否重试。
4. 在文件选择或确认时点“取消”，访客会直接退出，不连接平板。此时平板上的授权仍在等待，可在平板侧撤销或等其过期。已经连接后中断要重新授权。任一侧结束均不删除已经发布的文件。

用户也可以在脚本目录运行 `/usr/bin/perl ./choose.pl menu --rec`。此入口不安装后台服务，不开放共享目录或主机监听端口。需要系统 Perl、`IO::Select`、`osascript`、`route`、`ifconfig` 和 `arp`。访客时限为 90 秒，宿主的授权时限独立计时。桌面通知、文件选择器、macOS 本地网络权限和真实拨号尚待设备验证。

### 如何限制连接

文件名和授权码通过系统对话框读取。先检查路径、重名和文件类型。只允许通过当前直连的 `enN` 接口，以匹配的本地地址和 `SO_DONTROUTE` 连接固定地址 `192.168.77.4:8080`。握手后重新核对接口、两端地址及 libslirp 的虚拟邻居地址。校验失败不发送授权码或文件。上面的检测用于防止误走其他网络，不能替代本机授权。协议只用于可信的本机虚拟链路，没有对外传输加密。

| 构建 | 允许的访客地址 | 约束 |
| --- | --- | --- |
| FILE-5 兼容模式 | `192.168.77.2` | 访客菜单检查原 XnuEthernet 网卡地址 |
| `--wifi-route` | `192.168.77.16–31` | 由 [WIFI-10 补丁](../tools/boot-menu/wifi/xnu-net-route.patch) 分配，网关、DNS、文件别名均排除在外 |

无线模式在网络主循环中记录成功送出的 DHCP ACK、对应 MAC 与有效期。未确认的 OFFER、已过期租约或 MAC 不匹配均不能开启文件传输。首次握手会锁定当前 IP 与源端口，不允许另一张已有租约的网卡接续。切换接口后请重新授权。这个变体在临时目录给 [FILE-5 分类器](../tools/installer/network/rec-files.h)叠加[租约段补丁](../tools/boot-menu/files/rec-files-route.patch)，不改原无线输入。去掉 `--wifi-route` 即可构建旧地址模式。

### 离线复现

沿用 FILE-5 的工具链和无线 `STATION` 目录。使用两个新目录。测试只运行隔离入口，沿用实际网络程序的 DHCP 配置和事件循环，禁止接入真实网卡。替换 macOS 对话框、命令输出和最后的拨号系统调用，实际运行访客路径处理、路由判断、单文件收发、ARM64 libslirp 和文件助手。

```bash
set -eu
B="$PWD/out/rec-files-menu-example"
mkdir "$B"
export YUDI_FLOW_OUT="$B"
export YUDI_RADIO_LIBS="$(realpath "$STATION/run")"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
bash tools/boot-menu/files/build-flow.sh "$STATION" "$B/wifi" --wifi-route
export YUDI_FILES_WIFI=1 YUDI_FLOW_FIXTURE="$B/wifi/flow"
export YUDI_EXCHANGE_ARM64="$B/wifi/helper/yudi-exchange"
python3 -B tests/test_fox_file_menu.py -v
bash tools/boot-menu/files/build-flow.sh "$STATION" "$B/legacy"
export YUDI_FILES_WIFI=0 YUDI_FLOW_FIXTURE="$B/legacy/flow"
export YUDI_EXCHANGE_ARM64="$B/legacy/helper/yudi-exchange"
python3 -B tests/test_fox_file_menu.py -v Menu.test_menu_import_export Menu.test_cancel_name_and_direct_route
python3 -B tests/test_fox_file_flow.py -v
```

[访客入口用例](../tests/test_fox_file_menu.py)在无线模式通过 3 项，兼容模式通过 2 项，另有 7 项原传输回放通过。以太网 `.16` 导入 74,263 字节，无线 `.17` 在单独授权后导出 74,286 字节。两次均核对原件、回执和新副本。还验证了取消、重名、网关路由、错误邻居、握手时换接口、未确认租约和另一接口的迟到包。尚未验证租约自然到期、真实休眠或跨无线热点恢复。

## FILE-7 平板端的单次授权

[授权控制器](../tools/boot-menu/files/authorize.c)已能为本次选中的一份文件发放授权，等待接收确认，再关闭通道。它复用原收发代码，一次调用只运行一个前台进程。无需另开目录服务或 TCP 监听。普通 `yudi-exchange` 不包含这些控制钩子。两种程序不要同时启动。

**当前没有可点击的平板端授权菜单。** 独立模式下[橙狐已交出屏幕和输入](../tools/boot-menu/orangefox.patch)。现有 [guest.sh](../tools/boot-menu/wifi/guest.sh)只启动普通网络程序，未保留文件控制句柄。控制器补齐了 FILE-6 的宿主授权逻辑。仍需要界面提供者接收选择、展示私有码和取消按钮。不要把授权码写进终端历史、状态文件或共享日志。

### 上层会话的调用约定

沿用 FILE-5 的单个实验网络实例。可信启动器只创建一对 `socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)` 和一个与降权后网络程序同 UID 的 0700 空目录。网络进程继承 `pair[0]` 为描述符 3，目录为 4。上层留住 `pair[1]` 和目录，不能让其他进程继承。仅为显式传给子进程的描述符清除关闭位。

每次选择后由同 UID 的非 root 进程调用 `yudi-file-authorize send 90 1` 或 `yudi-file-authorize receive 90 1`。第一个参数按平板视角填写，`send` 导入 macOS，`receive` 从 macOS 导出。第二个参数为有效秒数，范围 1–90，包含等待确认和最后回执。第三个是当前网络进程的下一次授权编号，从 1 开始按次递增。调用时提供以下句柄。

| 描述符 | 来源与用途 |
| --- | --- |
| 0 | 私有确认管道的读端。发送只写 `ALLOW` 和换行，接收则写 `ALLOW 新文件名` 和换行。所有者保留写端，关闭写端或追加任意字节可取消。 |
| 3 | 只读打开的选中文件，或用于接收的独立私有目录。禁止把整个数据分区交给控制器。 |
| 4 | 仅用于这次界面展示的私有管道写端。收到 16 位十六进制码和换行后才能显示。无内容即关闭时不要展示旧码。 |
| 5 | 会话持有的 `pair[1]` 副本。控制器运行期间只有它能收发授权记录。 |
| 6 | 与网络进程共用的私有工作目录，不能同时用作文件接收目录。 |

控制器独占本次工作目录，核对上一次编号和状态。文件检查通过后申请 `G`，收到网络确认才展示授权码。完成后发 `D` 并等待协议栈收到最终确认。中途取消、到期、助手失败或收到正常终止信号时，先请求 `X` 关闭双向过滤许可，再关闭文件连接，避免提前发出空的 FIN+ACK。控制通道失联、回执异常或控制请求超时则停用该网络实例的文件授权，本地 DHCP 可继续运行。

界面应等待进程退出并收起授权码。每次仅允许一笔请求。用进程输出的固定状态和退出码更新本次会话。

| 结果 | 界面处理 |
| --- | --- |
| `FILE7 confirmed`，0 | 本次传输已确认，下一次编号加一。macOS 的本地落盘仍以访客结果为准。 |
| `FILE7 unused`，1 或 2 | 尚未发放授权。检查选择、名称和调用条件，不递增编号。参数错误或并发拒绝也可能直接退出 2。 |
| `FILE7 revoked`，1 | 已撤销，保留原件，下一次编号加一。 |
| `FILE7 uncertain`，3 | 已发送或可能已发布，最后确认不完整。检查目标，禁止自动重发或删除。若控制通道也断开，停止本会话的文件操作。 |
| `FILE7 lost`，5 或无法确定状态 | 关闭本地控制端，保留现场。不得在本会话猜测编号或强行恢复。 |

强制杀进程或断电不能保证有清理机会。上层若遇到异常退出，需关闭持有的控制端，避免残余许可被复用。不要按文件名自动删除残留文件。

### 单次授权离线回放

先使用 FILE-6 的 `--wifi-route` 构建和测试环境，保留 `B`、`STATION`、`YUDI_FLOW_OUT`、`YUDI_RADIO_LIBS` 和 `QEMU_AARCH64`。以下步骤由普通 Linux 用户执行。

```bash
bash tools/boot-menu/files/build-authorize.sh "$STATION" "$B/authorize"
export YUDI_FILES_WIFI=1 YUDI_FLOW_FIXTURE="$B/wifi/flow"
export YUDI_EXCHANGE_ARM64="$B/wifi/helper/yudi-exchange"
export YUDI_AUTHORIZE_ARM64="$B/authorize/yudi-file-authorize"
python3 -B tests/test_fox_file_authorize.py -v
```

[6 项联测](../tests/test_fox_file_authorize.py)使用同一 ARM64 网络主循环、真实授权控制器、实际收发与访客脚本。只模拟上层选择、访客系统界面和虚拟网络对端。验证双向交付、拒绝和并发保护、菜单退出、正常终止与过期、半途取消再授权、发布后丢回执保留副本及重名拒绝、控制失联后 DHCP 继续应答。原独立助手在同一工具链下重新构建后逐字节相同。未启用默认安装或真实传输。

## FILE-8 开机前选择，桌面上领取

可选实验入口，未打进默认镜像。橙狐菜单动作、单文件授权控制器与虚拟网络已经通过离线回放。实机屏幕、触摸、权限和完整开机流程待验。

### 用户操作

1. 在橙狐解锁数据后打开重启菜单。照常选“macOS · 独立启动”不会创建文件授权。
2. 选“macOS · 发送一份文档”，从内部存储 `Download` 目录直接选一份普通文件，最多 64 MiB。或选“macOS · 接收一份文档”，将副本保存在 `/data/adb/yudi-macos/file-inbox`。收件箱按本次生成的新名字保存。结束独立会话后需在橙狐文件管理器取走副本。
3. 核对方向和名称，记住本次 16 位码。两分钟内滑动确认并启动。返回或回到首页会取消未确认的选择。确认页禁止橙狐截图，滑动时清屏。暂未验证所有录屏途径。
4. 滑动后 15 分钟内进入桌面，双击 FILE-6 的 `Exchange.command`。从平板发来的文档选“接收副本”，反方向选“发送副本”。输入本次授权码。访客首次发起合格连接才开始 90 秒收发时限。访客选择阶段取消不连接，平板仍在本次准备期限内等待。结束独立会话或等待到期可放弃未领取的选择。
5. 只允许领取一次。若源文档被修改、连接失败、超时或不确定上一份是否已保存，请先检查目标。重试需回到橙狐重新选择。不会自动重发或覆盖同名文件。

### 实际接入点

- [菜单补丁生成器](../tools/boot-menu/files/pick-ui.py)作用于已应用本项目菜单改动的完整 OrangeFox 源码树。重启菜单是覆盖层，只有专用确认页能执行新的滑动动作。授权码由专用文本绘制路径显示，不复制到普通标题、界面变量、命令参数或日志。
- [一次选择](../tools/boot-menu/files/pick.hpp)在橙狐中持有已打开的文件描述符。逐级拒绝符号链接，拒绝多硬链接和非普通文件。领取前复核文件长度、链接数和状态变更时间。接收目录只在确认且原启动预检通过后准备。仅本次准备期保留根用户私有 Unix 控制套接字，不开放目录、网络端口或后台服务。
- [临时构建](../tools/boot-menu/files/pick-stage.py)单独生成 `guest.sh`、网络程序与授权控制器源码。[网络入口](../tools/boot-menu/files/pick-net.h)在降权前连接橙狐的私有会话。首个通过租约、网卡、地址和校验和检查的 SYN 才通知橙狐。只暂存这一包，待控制器确认授权才交给 libslirp。
- 原先等待访客退出的橙狐进程只在领取时启动一个降权子进程，传入已选文件或私有收件目录、控制连接、工作目录和两条私有管道。此变体的描述符 4 只读，接收已在本机确认的码，不能与 FILE-7 原始控制器混用。正常传输等待最后 ACK。退出时只移除专用套接字和空工作目录。
- 在带文件菜单的独立启动包中，`yudi-net-pick` 以 `xnu-net` 的名称替换同批站点程序。只启动一个网络进程。普通镜像或没有选择文件时不开放交换，见[文件菜单联合装配](#文件菜单联合装配)。

### 单独构建与验收

沿用 FILE-6 的工具链和 `STATION`，另需 C++17 编译器。`REC` 指向已叠加当前 `orangefox.patch`、`yudi-once.hpp` 和所需菜单补丁的完整固定版恢复源码树。下列步骤在隔离目录中验收，不向原树应用补丁。

```bash
set -eu
B="$PWD/out/rec-files-pick-example"
mkdir "$B"
export YUDI_RADIO_LIBS="$(realpath "$STATION/run")"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
bash tools/boot-menu/files/build-pick.sh "$STATION" "$B/build"
YUDI_PICK_BUILD="$B/build" python3 -B tests/test_fox_file_pick.py -v
python3 -B tools/boot-menu/files/pick-ui.py "$REC" "$B/recovery.patch"
YUDI_PICK_ORANGEFOX="$REC" YUDI_FLOW_OUT="$B" python3 -B tests/test_fox_file_pick_ui.py -v
```

[6 项联合回放](../tests/test_fox_file_pick.py)覆盖模拟等待超过 90 秒后的双向传输、返回取消、两段超时、链接拒绝、已选文件变更、未领取时退出和授权失败后再次获取地址。只用合成文档和测试专用假码。[菜单回放](../tests/test_fox_file_pick_ui.py)在临时目录应用补丁，解析页面并编译实际菜单动作，替换系统状态和显示函数，检查覆盖层进入、按键返回、录屏阻断、忙碌拒绝、滑动确认与普通入口。文件菜单镜像已离线打包，真机 SELinux 权限、用户切换与屏幕清除待验。

## FILE-9 接入带首次使用提示的橙狐

此候选沿用 FILE-8 的操作步骤。普通启动、首次使用提示、音量键快捷操作、交接时暂停 MTP、历史结果与恢复入口均保留。文件交换单独启用，只在用户确认的本次启动中开放。橙狐已把屏幕交给 macOS 后，平板端不再弹窗。

### 选择、撤销与失败处理

- 橙狐原文件选择器在目录无法打开时会尝试列出上一级。文件交换页固定在主用户的 `Download` 目录，逐级打开且不跟随链接。目录不存在或被替换时停止列举，隐藏项、子目录、特殊文件、多硬链接及超过 64 MiB 的文件均不可选。普通文件管理器保留原来的行为。
- 选择页和授权页禁用橙狐截图动作。确认后清除授权画面。助手缺失或不可读时拒绝本次文件入口。回到橙狐后若没有确认回执，先在目标端核对是否已有副本，避免重复发送。
- 领取时仅传递本次需要的文件描述符。助手清空附加组，以 UID/GID 2000 及固定环境运行。会话结束先撤回许可，保留主启动进程的退出结果供原逻辑处理。仅在助手迟迟未退出时，才分两次各等待 2 秒并终止本次尚未回收的助手子进程。助手失去父进程时也会收到终止信号。
- 恢复镜像内 `/system/bin/yudi-files` 必须归 root 所有，目录和加载器、`yudi-file-picked` 在装配前用 `0755`，`libc.so.6` 和 `libcrypto.so.3` 用 `0644`。`mkbootfs` 打包后目录可能为 `0751`，UID 2000 仍可按固定路径访问。核对镜像时要求该用户能进入目录、读取库、读取并执行程序，组及其他用户不可写。构建宿主上的 `umask 077` 会使复制后的库仍只有所有者可读，装配时需明确设定权限。

### 离线重建

沿用 FILE-8 的 `B` 与配套运行库。`FOX16` 为固定的 OrangeFox 16 树，`ORIGINAL_BUILD` 为上次完整构建目录，`KIT` 为带首次使用说明、历史恢复与暂停 MTP 补丁的配套输入。新增开关只作用于本次增量重链。输出路径需位于主仓 `out/`，且不可预先存在。

```bash
set -eu
NEXT="$PWD/out/rec-file-menu-example"
YUDI_REC_FILES=1 bash tools/boot-menu/relink-mtp.sh \
  "$FOX16" "$ORIGINAL_BUILD" "$NEXT" --history "$KIT"
(cd "$NEXT" && sha256sum -c history.sha256)
# 以同批菜单为基线，在临时副本中撤去本次文件菜单补丁
cp -a "$NEXT/menu" "$B/menu-base"
(cd "$B/menu-base" && GIT_CEILING_DIRECTORIES="$B" git apply --no-index -R file-menu.patch)
YUDI_PICK_ORANGEFOX="$B/menu-base" \
  YUDI_PICK_CHECK_USER="$B/build/user" YUDI_FLOW_OUT="$B" \
  python3 -B tests/test_fox_file_pick_ui.py -v
```

[组合菜单](../tools/boot-menu/files/menu-overlay.py)在已有首次使用页面上调用[文件选择补丁生成器](../tools/boot-menu/files/pick-ui.py)。增量重链得到 `history/recovery`，必须搭配同次生成的 `menu/gui/theme/portrait_hdpi/pages/reboot.xml`、授权助手和网络运行件。单独替换可执行文件无法显示新入口。

[权限与生命周期回放](../tests/fox_files_pick_lifecycle.cpp)使用合成目录、私有 Unix 套接字和隔离的测试子进程，覆盖会话提前结束、正常撤销、助手失去响应和工作目录清理。`YUDI_PICK_CHECK_USER` 指向装配前的实际运行件目录，测试按构建用户检查所有者。装入恢复镜像后仍需核对 root 归属。离线证据未覆盖实机 SELinux、加密数据目录访问、本地触摸、显示清除和完整开机后的 Finder 收发。

## 文件菜单联合装配

此选项用于 B13 的 `fki-loans-v1` 实验包。旧版工具链与输入可在历史提交 `9bff44a` 的 `docs/REC-JOINT-INPUT.md` 中查阅。现行流程见[原生启动包](../tools/gpu-native/launch/README.md)。先按上一节增量重链。`INSTALLER` 指向同批解包目录，需含 `rec-radio/`、`rec-wlan/`、`rec-files/` 和 `rec/`。`STATE` 与 `FIRMWARE` 是本机记录和对应固件，`GUEST` 为原访客配套目录，`BRIDGE`、`PEN`、`SCAN` 是输入桥、笔和扫描配套，`ROUTE_KC` 是本批无线访客目录。使用绝对路径和全新的输出目录。

```bash
set -eu
IMAGE="$PWD/out/rec-files-image"
PREPARED="$PWD/out/rec-files-prepared"
YUDI_REC_FILES=1 YUDI_REC_KIT="$INSTALLER" YUDI_REC_ACCESSIBILITY=1 \
  YUDI_REC_PEN=1 YUDI_REC_KEYBOARD=1 bash tools/boot-menu/repack-panel.sh \
  "$FOX16" "$ORIGINAL_BUILD" "$IMAGE" --history "$NEXT"
YUDI_INSTALLER_DIR="$INSTALLER" python3 -IB tests/test_fox_file_bundle.py -v
python3 -IB "$INSTALLER/prepare.py" --rec-state "$STATE" --firmware "$FIRMWARE" \
  --output "$PREPARED" --rec-guest "$GUEST" --rec-inputs "$BRIDGE" "$IMAGE" "$PEN" "$SCAN" \
  --rec-wlan "$ROUTE_KC" --rec-files
python3 -IB "$INSTALLER/rec/tools/boot-menu/rec-local.py" --check-pair "$IMAGE" "$PREPARED"
```

以上命令只准备和核对本地文件。结果应为 `YUDI_REC_PAIR_OK`，`exchange` 为 `single-selection-v1`，`wifi` 为 `route-v2`。首次使用前，需通过已有的文件渠道将 `rec-files/Yudi-Exchange.zip` 放入自己的 macOS 并解压。装配不会改写工作盘或自动安装访达助手。先核对原文件与收件位置，传输失败时保留原件。

本地镜像核对了 15 项恢复输入和 79 项启动文件。相较同批无线版，恢复程序和重启页有变，新增 4 个助手文件。启动包仅替换 `rec-wifi/guest.sh`、`rec-wifi/xnu-net` 和两份 `REC-INPUT` 清单。离线回放拒绝新旧混搭，恢复时须同时选回旧镜像与对应启动包。授权工作目录不符合要求时，本次交换关闭，网络继续服务。实际触摸、收发、无线连接与重启后的恢复仍待实机验证。

## FILE-10 没有电脑时首次领取访达助手

**这是独立的可选构建。** 只有橙狐重启菜单显示“macOS · 首次领取助手”时才能按下面的步骤领取。FILE-9 的默认配套仍可从安装包手动取出助手。新入口不使用安装盘、共享目录、ADB 或外网，不自动写入 macOS 工作盘。

### 在平板上操作

1. 在橙狐解锁主用户，选择“macOS · 首次领取助手”。核对文件名 `Yudi-Exchange.zip`，记住本次 16 位授权码。两分钟内滑动确认。返回或回到首页可取消。
2. 进入 macOS，打开“终端”。只在本机 REC 虚拟网卡已连接、没有 VPN 或同网段冲突时使用。15 分钟内在希望保存文件的目录执行下面一条命令。屏幕如分两行显示，在两行之间加一个空格。

   ```sh
   curl -q --noproxy '*' -fu yudi -OJ http://192.168.77.4:8080/get
   ```

3. 在 `curl` 的密码提示下输入刚才的授权码。这里仅使用一次性码，请勿输入系统密码，也不要把码写入命令行、网址或日志。首次连接会消耗授权，输错需重新授权。
4. 成功后在终端运行 `open .`，在访达中解压 `Yudi-Exchange.zip`。如已有同名文件，保留原件，先核对内容再决定是否重新领取。下载中断也可能留下不完整的 ZIP，先不要运行。可用 `shasum -a 256 Yudi-Exchange.zip` 与同批配套中 `rec-files/files.json` 的 `finder` 对照。
5. 助手与 `choose.pl` 保持在同一目录。下次从橙狐选择发送或接收文档，使用 FILE-8 的操作步骤。首次领取用掉的授权不能再取个人文件。

### 首次领取与普通文档分开授权

- 只有用户从专门入口确认后，原单次授权控制器才以 `first` 模式启动。橙狐只打开本机 `/system/bin/yudi-files/Yudi-Exchange.zip`。拒绝链接、非普通文件、非 root 所有的文件和权限不符的目录或文件。无需先复制到 `Download`。
- [只读入口](../tools/boot-menu/files/first/read-only.h)复用原虚拟网卡、已确认租约、一次性码、超时和关闭处理。只接受固定地址的 `GET /get`。授权头采用终端内置的 HTTP Basic，**内容没有加密**。地址仅供本机隔离通道使用。请勿改成其他地址，避免经代理、VPN 或路由冲突发送授权码。
- [生成器](../tools/boot-menu/files/first/stage.py)调用配套原有的 `finder()`。传输前再次检查将要发出的内存副本与编译期固定的长度及 SHA-256 一致。原文档收发的 `/v1/file`、返回动作与普通启动保留。即使把同一个 ZIP 当作文档选中，也不能通过 `/get` 读取。
- 访客收到声明的字节数后首先关闭连接。原网络轮询仍要求双向 FIN 和末次 ACK。这只能证明网络交付，不能证明访达解压或持久保存成功。

### 离线构建和验收

复用 FILE-9 的 `STATION`、`BUILD` 和 `NEXT`，分别为无线工具链目录、已有 FILE-9 控制器构建目录、已生成文件菜单的增量链接目录。以下操作仅在主仓的新输出中生成候选、套用测试副本和联测，需要宿主 `curl` 支持 Unix 套接字。

```bash
set -eu
FIRST="$PWD/out/rec-files-first-example"
mkdir "$FIRST"
bash tools/boot-menu/files/first/build.sh "$STATION" "$BUILD" "$FIRST/build"
python3 -IB tools/boot-menu/files/first/stage.py menu "$NEXT/menu" "$FIRST/first.patch"
export QEMU_AARCH64="$(command -v qemu-aarch64-static)"
test -x "$QEMU_AARCH64"
export YUDI_RADIO_LIBS="$(realpath "$STATION/run")"
export YUDI_PICK_BUILD="$FIRST/build"
export YUDI_FIRST_MENU="$(realpath "$NEXT/menu")"
export YUDI_FIRST_FLOW="$(realpath "$BUILD/flow")"
python3 -IB tests/test_fox_file_first.py -v
```

[联测](../tests/test_fox_file_first.py)只使用合成文件和测试码，编译实际选择处理逻辑，以私有 Unix 套接字连接真实 `curl`，模拟以太网端点，并经过 ARM64 网络轮询、libslirp 和授权控制器。9 项回放覆盖首次领取、包缺失或链接、错码、被修改的包、错误路径、夹带请求体、重名保留、普通授权禁止首取及原文档协议。

**装配边界**　在新的临时构建目录中将 `first.patch` 叠加到 FILE-9 菜单之后，再重链橙狐并纳入对应界面 XML。恢复镜像应选 `build/user/` 下的同批文件，保留加载器及助手 `0755`，库及 ZIP `0644`，均归 root 所有。装配和恢复清单需同时绑定 ZIP、增强的控制器、菜单与对应运行件。原 FILE-9 清单只识别四个助手文件，不能直接覆盖已配对的镜像。仍待联合镜像、实机触摸、macOS 本机 `curl`、文件权限与访达验收。
