# tools

设备与访客的辅助脚本（MIT）：

- `cinject.sh` — 向访客控制台（`/dev/console`）追加命令（fki 按偏移顺序读取，只能 `>>` 追加）
- `inject.sh` + `xnu-input.py` — 键鼠注入（EV_KEY/EV_REL/EV_ABS 的 8 字节 evdev 记录写入 `input-in`）
- `dns_start.sh` — 为 `xnu0` 网卡启动 dnsmasq（访客 DHCP/DNS）
- `p2_host_up.sh` — 恢复 `xnu0` 地址、策略路由、dnsmasq 与 HTTP 文件服务
- `host_net_probe.sh` — 链路计数器增量诊断
- `serve_guest.sh` — 在容器里（重）启动访客文件服务（8080）
- `switch_apt_mirror.sh` — 容器 apt 源切换（构建加速）

访客网络要点：Android 的 `31000: from all fwmark 0x0/0xffff iif lo lookup wlan0`
会抢走回包，需 `ip rule add to 192.168.77.0/24 lookup main priority 30000`。
