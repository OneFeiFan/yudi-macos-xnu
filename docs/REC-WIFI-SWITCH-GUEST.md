# 从 A 离开后再确认 B

访客隔离候选，尚未安装。使用[双目标菜单](REC-WIFI-SWITCH-MENU.md)前仍要逐个批准两个指定的开放接入点。A 上网后，在 macOS 手动离开 A，等离网完成，重新扫描，再选 B 并在前台确认。两个网络同名时按接入点地址区分。回执未到时请等待，授权过期或第二个目标丢失时应返回橙狐重新选择。

## 本次修复

现役桌面版在 A 在线时也能扫描。手动离开 A 后，之前 30 秒内的扫描仍可触发 B 的提示。回放确认，在用户确实回复同名热点 B 的准确地址后，访客能发出基于旧扫描的 JOIN。宿主的第二次授权另有新扫描约束，未观察到实际误连。

[投影脚本](../tools/boot-menu/wifi/switch/guest/stage.py)在全新桌面源码投影上核对四个输入，再应用 [after-leave.patch](../tools/boot-menu/wifi/switch/guest/after-leave.patch)。只改变以下处理。

- 后台扫描照常返回结果。只有在未关联、访客也未报告在线时发起并成功结束的同一笔扫描可以用于桌面确认。
- 显式离网时立即清除扫描资格。未结束的扫描走原有 END 和有上限的重试，避免迟到结果重新激活旧列表。
- 旧队列尚在退出，或 LEAVE 仍在等待宿主回复时，新的扫描或 JOIN 返回忙。沿用原有回执和定时器，无主动重连。B 仍需新的系统请求、同一张票和精确的 SSID 与 BSSID。

## 离线复现

在主仓根目录使用 C11、C++17、ASan、UBSan 和 Python 3。第一条命令用于复现旧问题，第二条检验候选。两者都使用实际 WCL 站点、前台确认处理、队列所有权代码与模拟的 IOKit、时钟及无线回复。

```bash
YUDI_SWITCH_BEFORE=1 python3 -B tests/test_fox_wifi_switch_guest.py
python3 -B tests/test_fox_wifi_switch_guest.py
```

同名 A 和 B 仅末位地址不同。测试覆盖 A 上网后扫描、离网回执前抢先重试、旧列表失效、错地址与 A 的旧票被拒、重新扫描后确认 B、两次交还 en0，以及第二次离网时正在扫描且 END 忙一次的收尾。旧版回放中的宿主拒绝由夹具注入。

沿用[桌面与电源配套](REC-WIFI-UI.md)的工具和路径。`DESKTOP_KC` 是含 `desktop.json` 的原桌面 KC 目录，`APP` 是同版确认器构建目录。使用已安装 Capstone 的解释器。若依赖装在 Python 用户目录，请保留用户包搜索路径。

```bash
D=tools/boot-menu/wifi/switch/guest
nice -n 15 python3 -B "$D/link.py" "$INSTALLER" "$STOCK_KC" "$DVM_TREE" "$NET_HEADERS" \
  "$PEN" "$ROUTE_KC" "$POWER" "$DESKTOP_KC" "$APP" out/rec-switch-guest/probe
```

每次链接需指定新的输出目录。独立诊断文件 `switch.json` 和 `switch.kc` 不使用安装器的文件名，不更新既有锁。基准 KC `398c887f`，本次诊断 KC `c977fef3`。对照基准，五个网络对象中只有 `station-probe.o` 改变。保留原来的笔、键盘和电源驱动，arm64e 链接含 8 个自定义驱动和 97 项预链接记录。

## 仍需核对

- LEAVE 回执与宿主清完旧 DHCP 和临时配置的时间不同。访客无法从现有回执判断宿主已进入 `YS_SECOND`。若扫描在清理过程中到达，宿主仍可能拒绝。不能用固定等待或代替用户重试来假定换网已获批准。
- 保留原宿主的错误处理和独立授权判断。离网失败、超时或旧授权失效都不能作为 B 的联网证明。
- 需要新配对和实机验收才能发布。尚未验证真实菜单是否自动重扫、前台权限、接口异步注册与实际租约。SDK 第 16 槽保留项与框架未支持的 Dispatch 差异沿用原记录，仅做静态对照。
