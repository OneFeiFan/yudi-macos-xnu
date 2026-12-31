# 独立模式 Wi-Fi 唤醒后的过期回执

本页记录早期热点预授权方案。现行连接方式见[原生 Wi-Fi](REC-WIFI-NATIVE.md)。

本轮只改 [WPA 站点投影](../tools/boot-menu/wifi/workday/stage.py)。在 [4a497859 的租约、路由与 DNS 核对](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-RETURN-PATH.md) 上修复未送达的成功回执。编译与合成故障回放已通过。没有在平板加载，也没有调整默认连接行为或增加服务。

## 原因与边界

- 宿主 [DHCP 脚本](../tools/boot-menu/wifi/lease/hook.sh) 用 `/proc/uptime`，[租约监督](../tools/boot-menu/wifi/lease/supervisor.inc) 用 `CLOCK_BOOTTIME`。这两处已经计入休眠，不依靠 UTC。沿用前一版的有效租约、地址、接口、路由和解析文件校验。
- 旧 [扫描器](../tools/boot-menu/wifi/scan.c) 以 `CLOCK_MONOTONIC` 计算 18 秒，休眠冻结计时。即使数据已到站点，写共享槽忙时 [事件循环](../tools/boot-menu/wifi/scan-run.inc) 先重试发布，跳过截止检查。写成功还会把 [扫描时间](../tools/boot-menu/wifi/approve/producer/permit.inc) 改成补交时刻。
- 旧站点拿到地址就置 `active`，共享槽尚未接收首次 JOIN 时也可能绕过 28 秒限制。仅在本地活跃且已确认所有权后，才可长期使用租约。首次写入前还要重读包含休眠的时间，拒绝超过加入期限或租约期限的回执。已确认连接仍按原路径核对续租和离开。
- 新投影将扫描和换网等待统一为 `CLOCK_BOOTTIME`，保留换网时先前消耗的预算。每次写扫描回执前检查原期限，超期后清零记录并返回原请求的错误。有效重试沿用收到最终数据页的时间。仅改变站点内部时间语义，沿用共享槽、请求身份及原有离开和回收通道。

这些措施在事件循环获得执行机会时生效，不会唤醒平板。访客 [station-probe.cpp](../tools/boot-menu/wifi/station-probe.cpp) 有 20 秒扫描、32 秒加入的进度检查和独立的连续时间授权。访客真实休眠行为、已经送入共享槽的旧结果，以及最后一次检查到内核接受写入之间的窗口均未由本轮解决。暂不能断言旧版实机菜单曾显示这类结果。

## 复现

从主仓运行。回放只需当前源码、C 编译器和 ASan/UBSan。构建另需 [上轮](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-RETURN-PATH.md) 的 WPA 2.10 已编译输入、前版站点与收据以及 AArch64 交叉工具链。请使用新的输出目录。构建只复用旧对象，重新编译载入该投影的 `main.c` 并链接，不覆盖前版。

```sh
d=out/rec-workday-wifi-1228
mkdir -p "$d"
export TMPDIR="$PWD/$d"
python3 -IB tests/test_fox_workday_wifi.py
python3 -IB tools/boot-menu/wifi/workday/stage.py \
  out/rec-wifi-address/station out/rec-wifi-path-1228/station "$d/rebuild"
```

[回放](../tests/test_fox_workday_wifi.py) 复用上版的真实租约脚本和共享槽接收逻辑。[扫描夹具](../tests/test_fox_workday_wifi.c) 用进程内 Unix 数据报传入合成 BSS 末页，独立控制两个时钟。未访问真实网络。结果保存在 `out/rec-workday-wifi-1228/`。

| 注入点 | 4a497859 | 04c7a4a3 |
| --- | --- | --- |
| 最后数据页到达时休眠已满 18 秒 | 成功 | 拒绝 |
| 槽忙后 48 小时再发布扫描 | 成功并刷新时间 | 拒绝并清空记录 |
| 首次写被中断，距截止还剩 1 毫秒 | 成功并刷新时间 | 成功且保留原时间 |
| 首次 JOIN 回执堵塞，28 秒再提交 | 成功 | 拒绝，通知原 DHCP 子进程退出，回收原键 |
| 本次检查已通过，打开写接口时跨过首次期限或较短租约 | 成功 | 均拒绝 |

新站点还拒绝过期的换网预算、无效时钟和越过请求起点的回拨。第 27 秒完成首次回执的连接第 50 秒仍可正常使用。`replay.log` 与 `write.log` 分别对应正常重试和最后写入窗口。`abi.json` 记录与上一版相同的 363 项动态导入及 5 个依赖库。`build.log`、`SHA256SUMS` 与下列两项是本轮独立构建证据。

| 文件 | SHA-256 |
| --- | --- |
| `station/wpa_supplicant` | `04c7a4a3191df694d37b5138cb72dd09257fab5e456a8bdd59135b75a32c0e3c` |
| `station/station.json` | `aa219d64f0bbe702c2330ac9043e20e9b0cf833d1a6b7edd63e9b1de65e11b60` |

必须由联合构建把新站点、启动校验摘要和输入组件一起配对。禁止把单个 ELF 覆盖到旧恢复包。回退需选择先前完整配套。下一步用相同物料核实真实挂起、计时推进、菜单放弃过期请求并重新扫描、仍有效的连接及重新获取地址后的 DNS 和应用流量。
