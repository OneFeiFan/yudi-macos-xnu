# 原生 Wi-Fi 首帧前的工作队列故障

[首包装机](REC-COMPLETE.md)的 `710b9aac` 在 `YudiWifiAbi::init` 后终止，使用 `2ee97748` 访客内核集合。新版 `e062e4ff` 已交叉编译和离线核验，尚无实机结论。继续保留已进桌面的 `b547db48` 配套。本文中的 KC 和锁文件均不能单独用于设备更新。

## 证据与修复

用 [核验脚本](../tools/boot-menu/wifi/queue/init/audit.py) 比对故障记录与相同 SHA-256 的 KC。映像基址一致，异常 PC、LR、异常类型、空地址、空接收者和八个回溯帧均匹配。成功对照也多次打印初始化日志，仅凭最后一条消息不能判断原因。

1. `IOService::startCandidate` 调用 `YudiWifiAbi::start`。原代码在进入父类启动之前创建 [CoreCapture 日志管道](../tools/boot-menu/wifi/queue/logger/capture.inc)。
2. `CCPipe::startPipe` 进入 `CCLogPipe::start`，由 `getProvider()` 取到刚开始启动的控制器，继而通过 `getWorkLoop()` 调用控制器第 403 槽。此时 [队列所有者](../tools/boot-menu/wifi/queue/owner.inc) 还没有执行首次创建，返回空指针。准备调用 `IOWorkLoop::addEventSource` 时读取该空对象，发生访问异常，指令落在 `CCLogPipe::start + 0x1d0`。
3. [最小改动](../tools/boot-menu/wifi/queue/init/stage.py) 在身份、无线状态校验通过后先调用原来的第 401 槽创建工作队列，确认 `getWorkLoop()` 与持有对象一致，再启动日志管道。创建失败直接拒绝启动。父类随后请求创建时沿用同一个实例，最后仍由控制器 `free` 释放。没有新增工作线程、队列或替代日志对象。

## 离线检查

干净源码用 C++17、ASan、UBSan 和 LeakSanitizer 执行下列命令。需要 Python 3.10 或更高版本和 `patch`，无需私有文件。

```sh
python3 -IB tests/test_rec_wifi_init.py -v
```

[用例](../tests/test_rec_wifi_init.py) 截取实际投影的控制器启动条件、队列访问器，并编译实际队列、日志与报告所有者。夹具替代系统服务、工厂和回调，在空队列处记录一次并返回失败。旧版触发一次，新版为零。新版本成功路径和重开各创建一次队列，覆盖工厂失败、工作循环不可见、同一时间有第二个控制器、管道创建或启动失败、父类后期失败及释放。该用例不执行真实内核，不能证明随后站点注册或联网成功。

## 本机构建和配对

先备齐 [上一版原生菜单](REC-WIFI-NEXT.md) 的所有 26B123 构建输入与其实际 `guest` 目录。使用含 Capstone 的 Python、LLVM 和已有工具链。输出目录必须尚不存在。

```sh
set -eu
s=tools/boot-menu/wifi/queue/init
d=out/rec-wifi-init-1228
mkdir -p "$d"
export TMPDIR="$PWD/$d"
nice -n 19 python3 -B "$s/link.py" \
  out/rec-accept-1228/installer private/repro-1212/pair-clean/tools/kc-stock.unpack \
  out/kc-source-1r38lndr out/ports-20261212/pad/drivers/common/network/include \
  out/rec-join-1228/local-set/pen out/rec-wifi-return/guest \
  out/rec-shift-1228/power out/rec-switch-guest/probe out/rec-desklife-1228/ui \
  "$d/linked"
python3 -IB "$s/check.py" "$d/linked/guest" out/rec-desklife-1228/ui
python3 -B "$s/audit.py" out/rec-accept-1228/installer/kernel \
  out/rec-wifi-next-1228/guest/kc.bin "$d/linked/guest/kc.bin"
```

`audit.py` 可另传 `--log` 加首包本机内核日志。缺少该参数只验证两套二进制。脚本不会输出原始日志和地址。新 KC 的实际调用顺序符合预期。重编后只有 `controller-probe.o` 从 `747b1509` 变为 `ab5890fe`。站点对象、输入、原电池、网络转发、WCL 和 ABI 检查保留。旧 KC 与旧收据传入新校验器时被拒绝。

| `out/rec-wifi-init-1228/` 中的文件 | SHA-256 或用途 |
| --- | --- |
| `linked/guest/kc.bin` | `e062e4ff19a3aef436ee04bff37dbb18e4def50e19502c5751e51e0b999048f7` |
| `linked/guest/menu.json` | `846a1d9a5224923de717c6db11b02e7e110b2450650b2f421d2ced3ec97bff1e` |
| `linked/desktop.lock.json` | `7e8aff3cb82df648c360f5d4c2c5cc2697616c1553503ccef053374aee19b777` |
| `linked/dependencies.json` | 投影前后的文件、目标对象与基线摘要 |
| `match.json`、`check.json`、`replay.log`、`build.log` | 实物栈与指令核对、配套身份、故障回放、编译记录 |

[配套检查](../tools/boot-menu/wifi/queue/init/check.py) 和 [锁文件](../tools/boot-menu/wifi/queue/init/desktop.lock.json) 需一同置于安装器同名目录。沿用既有桌面 UI、供电、输入和上代原生菜单校验。新版收据为 `rec-queue-init-v1`，桌面为 `desktop-init-v1`。已有 `5ac36f4c` 橙狐按序切换入口仍只认先前的 KC，[新候选](REC-SESSION-SAFE.md)已离线完成镜像、运行包和恢复配对。验收需确认实装版本、首次启动进入桌面、原生无线控制器与站点注册、真实扫描和退回稳定配套。
