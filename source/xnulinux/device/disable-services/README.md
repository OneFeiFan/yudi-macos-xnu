# 访客侧“不必要服务”禁用配置（2026-11-28）

## 背景（为什么需要）

这台 xnulinux 访客是验证版 VM，缺少若干真实硬件/设备服务。系统里有一批**同步等待型**调用，
在对应服务不工作时不是快速失败，而是永久阻塞，导致 UI 卡死、进程被 watchdog 杀掉：

| 现象 | 根因 |
|---|---|
| ControlCenter 每 6~20 秒崩溃（菜单栏图标/控制中心） | `com.apple.controlcenter` 启动时同步查 AirPlay（`APRKStreamRenderingManager getAdvertisingAccessMode` → `APSSettingsCopyValueEx` → `xpc_send_message_sync`），而 `AirPlayXPCHelper` 因**没有音频设备**（`AudioHardware XPC error 4099`）启动即退出（runs=75, exit 1），XPC 永远不回复 |
| ControlCenter / System Settings 启动后主线程卡死 | AppKit 启动时查 `MobileGestalt`（硬件强调色 `MGCopyAnswerWithError`），在 VM 里信号量等待不返回（`mobilegestalt.xpc` 交互问题，非服务未启动） |
| 开机后持续磁盘/CPU 占用 | Spotlight 索引（`corespotlightd`/`spotlightknowledged.updater` 还在崩）、`mediaanalysisd` 崩溃循环、`mobileassetd` 资产轮询 |
| 无声音 | VM 没有虚拟声卡（CoreAudio 报 `there is no system object`）；本配置不修硬件，只避免相关服务把 UI 拖死 |

## 交付物

| 文件 | 安装位置（访客内） |
|---|---|
| `disable-unneeded-services.sh` | `/usr/local/bin/disable-unneeded-services.sh` |
| `com.xnulinux.disable-services.plist`（LaunchDaemon，开机执行） | `/Library/LaunchDaemons/` |
| `com.xnulinux.disable-services-user.plist`（LaunchAgent，登录执行用户域部分） | `/Library/LaunchAgents/` |

脚本是幂等的；`launchctl disable` 的禁用状态写入系统数据库，**重启后仍然有效（长期关闭）**。

## 禁用清单

系统域：
- `com.apple.AirPlayXPCHelper`（无音频 → 启动即退出 → XPC 挂起）
- `com.apple.mobileassetd`（资产下载轮询）
- `com.apple.siriknowledged`（崩溃循环）

用户域（admin, uid 501）：
- `com.apple.controlcenter`（MobileGestalt/AirPlay 挂起崩溃循环）
- `com.apple.AirPlayUIAgent`
- `com.apple.mediaanalysisd`、`com.apple.photoanalysisd`、`com.apple.photolibraryd`
- `com.apple.spotlightknowledged` / `.updater` / `.importer`，并把 Spotlight 索引关掉（`mdutil -a -i off`）
- `com.apple.siriknowledged`

同时 kill 掉已运行的实例（ControlCenter / mediaanalysisd / photoanalysisd / mobileassetd / AirPlayUIAgent）。

## 安装（新部署时）

在访客里以 root 执行：

```sh
mkdir -p /usr/local/bin
cp disable-unneeded-services.sh /usr/local/bin/
chmod 755 /usr/local/bin/disable-unneeded-services.sh
cp com.xnulinux.disable-services.plist /Library/LaunchDaemons/
cp com.xnulinux.disable-services-user.plist /Library/LaunchAgents/
launchctl bootstrap system /Library/LaunchDaemons/com.xnulinux.disable-services.plist
launchctl bootstrap gui/501 /Library/LaunchAgents/com.xnulinux.disable-services-user.plist
sh /usr/local/bin/disable-unneeded-services.sh   # 立即生效
```

（uid 不是 501 时把 `gui/501` 换成实际用户；脚本内的 `UID_A` 会自动取 `admin` 的 uid。）

## 回滚

```sh
# 例子：恢复菜单栏状态图标/时钟
launchctl enable gui/501/com.apple.controlcenter
# 其余同理 launchctl enable <domain>/<label>
# 删除 plist：
rm /Library/LaunchDaemons/com.xnulinux.disable-services.plist
rm /Library/LaunchAgents/com.xnulinux.disable-services-user.plist
```

Spotlight 索引恢复：`mdutil -a -i on`。

## 验证结果

- 禁用后 60 秒内**没有新的 ControlCenter/Spotlight 崩溃日志**（此前每 6~20 秒一次）。
- 访客瞬时 top：`top` 采样自身 15%，`sysmond` 5%，`launchd` 2.6%，`kernel_task` 1.6%，其余 <1%——系统空闲时安静。
- 菜单栏右侧的 ControlCenter 图标/时钟消失（预期代价，可单独恢复）。

## 已知限制

1. **MobileGestalt 查询挂起未修复**：打开 System Settings 等 AppKit 应用仍可能卡几秒~更久；这是 VM 与
   `mobilegestalt.xpc` 交互的问题，需要驱动/模拟层提供硬件强调色答案，属于后续工作，不在本配置范围。
2. 没有音频设备（CoreAudio 报错），未提供虚拟声卡。
3. 本配置面向“最早验证版本”，以稳定/可用为先，禁用的功能（Spotlight 索引、照片分析、更新资产、Siri 知识库）
   都不是验证所需。

## 相关文件位置（本次会话）

- 访客内脚本：`/usr/local/bin/disable-unneeded-services.sh`、`/var/tmp/disable-unneeded-services.sh`
- 访客内 plist：`/Library/LaunchDaemons/com.xnulinux.disable-services.plist`、
  `/Library/LaunchAgents/com.xnulinux.disable-services-user.plist`
- 崩溃现场与栈：`/Library/Logs/DiagnosticReports/ControlCenter-*.ips`（多为积压旧报告）
- 本目录即备份；同时复制到项目仓库 `device/disable-services/`（待提交）
