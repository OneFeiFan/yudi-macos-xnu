# 原生 Wi-Fi 接口类型与介质

2026 年 12 月 28 日 · 小米平板 6 Max · 26B123

**实机已能枚举无线接口，Wi-Fi 开关仍被强制关闭。** [首次注册](REC-WIFI-BSD.md)后，`f64088b9` 修正了无线类型和介质。当前卡在[控制器初始化](REC-WIFI-CARD.md)。

## 为何配置中有 Wi-Fi，菜单中却没有可用接口

旧版 `c16a96c6` 的 `networksetup` 和 `ipconfig` 将 `en2` 列为 Wi-Fi，服务已启用。`airportd` 的 `_getIfListCopy` 返回 `-3903` 和零个接口。`ifconfig` 查询介质时返回 `SIOCGIFXMEDIA: Input/output error`。两版分别在启动后用同一组只读 ioctl 比较类型。

| 查询 | 有线 en0 | 旧无线 en2 | 实装 f64088b9 的 en2 |
|---|---|---|---|
| 接口类型、家族、子类型 | 6、2、0 | 6、2、0 | 6、2、3 |
| 功能类型 | 2，有线 | 2，有线 | 3，Wi-Fi 基础设施 |
| 当前介质 | 0x20 | 0x20 | 0x80 |
| 活动介质 | 0x100020 | 0x22 | 未关联时 0x82 |
| 介质查询返回条目计数 | 1 | 256 | 头部仍为 256，完整列表仅一项自动模式 |

直接查询使用 macOS 的 `SIOCGIFTYPE`、`SIOCGIFFUNCTIONALTYPE`、`SIOCGIFMEDIA` 和 `SIOCGIFXMEDIA`。以下命令用于该版本的 64 位访客，按实际设备名调整。它只查询头部和计数，不关联热点。另用 `ifconfig` 验证完整列表。

```sh
/usr/bin/perl -e '
socket(S, 2, 2, 0) or die;
for my $name (qw(en0 en2)) {
    for my $id (159, 173, 56, 72) {
        my $bytes = $id > 100 ? 32 : 44;
        my $request = 0xc0006900 | ($bytes << 16) | $id;
        my $data = pack("a16", $name) . ("\0" x ($bytes - 16));
        if (defined ioctl(S, $request, $data)) {
            print "$name id=$id ", join(",", unpack("x16L*", $data)), "\n";
        } else {
            print "$name id=$id failed\n";
        }
    }
}
'
ifconfig -m en2
networksetup -getairportpower en2
```

旧站点从 Skywalk 的以太网初始化函数取得注册描述，只设置了网卡地址。新版本保持以太网帧格式，在注册前指定 Wi-Fi 子类型、自动选择和未连接介质，通过现有控制器发布对应介质字典。它不会伪造关联、链路速度或电源状态，也不改变 `en0` 的所有权。实机 `airportd` 枚举数从 0 变为 1。只有 `autoselect` 出现在完整列表里，不能把头部的 256 当作支持的模式数。

## 复现与配套

1. 运行 `python3 -IB tests/test_rec_wifi_bsd.py BSDAttachment.test_wireless_registration -v`。用例覆盖已知模板、重复调用、拒绝未知字段、其他字节保持不变和介质发布失败时的清理。编译使用 Clang、ASan 与 UBSan。
2. 按[前版离线配套](REC-WIFI-BSD.md)准备相同的设备输入和环境。将变量 `W` 设为 `tools/boot-menu/wifi/queue/media`，`B` 指向 `out/` 下的新输出目录。保留原 `link.py` 的输入参数和 `package.py` 命令。链接前检查该系统版本的家族和介质字段，原生对象仅 `station-probe.o` 改变。保留 `c16a96c6` 配套作为下一条命令的前项。
3. 只执行本版的维护生成器和配对测试，替代前版的三个收尾命令。

```sh
python3 -IB "$W/transition.py" "$B/candidate"
python3 -IB tests/test_rec_wifi_bsd_transition.py out/rec-wifi-bsd-1874/candidate "$B/candidate"
```

本次 KC 为 `c9876311`，归档 `c0e603f6`，橙狐 `40b22255`，回退配套为 `0a98bb05` 与 `c16a96c6`。完整摘要由[维护脚本](../tools/boot-menu/wifi/queue/media/transition.py)和[内存预检](../tools/boot-menu/ram-profile/profile.py)固定。模拟环境下已通过配对升级、拒绝错配、回退和首块写入中断恢复。实机从 A 槽进入 macOS 桌面。接口注册成功，枚举和介质检查通过。开关仍为 `Off (forced)`，扫描、关联和切换未通过验收。
