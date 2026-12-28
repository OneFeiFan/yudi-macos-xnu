# 用当前电源配套提醒保存文档

在独立启动的 macOS 中，电量读数可能已经存在，访客却没有出现电池图标或低电提示。`Yudi-Watch.command` 是可选的前台提醒工具。它使用当前配套的原始电量读数和用户卷可用空间，不修改系统时钟、工作盘、驱动或关机流程。

## 怎么使用

1. 在普通桌面账号的访达中双击 `Yudi-Watch.command`。也可以进入脚本目录，在终端运行 `/bin/sh ./Yudi-Watch.command --watch`。请只打开一份。
2. 保持终端窗口打开。放电时，首次低至 15% 提醒保存并接入电源，低至 5% 升级为紧急提醒。主目录所在的 macOS 本地卷可用空间低至 1 GiB 提醒检查，低至 256 MiB 升级。多项变化合并为一次通知。
3. 需要结束时按 Control C。退出桌面账号、切换用户或访达退出时，脚本也会结束。它不添加登录项，不记录文档路径。系统通知权限和专注模式会影响横幅显示。

**工作盘的底层可用空间要单独确认。** macOS 的用户卷可能还有空间，实际存放稀疏工作盘的平板分区却已接近写满。当前 `desktop-power-v1` 提供电量与时钟，未提供该分区的实时可用块数。请保留宿主空间，空间紧张时暂停大文件复制，检查目标卷并保留原件。脚本不会把访客的 `df` 当作宿主余量，不会填盘、释放文件或强制关机。

## 修复的具体缺口

- [启动预检](../tools/boot-menu/storage/preflight.sh)会检查新载荷、密钥、稀疏区估算和低电。运行数小时后电量仍可能降低。
- [原提醒脚本](../tools/boot-menu/storage/office-agent.sh)只从 `YudiOfficeStatus` 解码宿主电量和空间。查询本轮锁定的 `398c887f…` 内核集合，`org.xnulinux.driver.XnuInput` 的 `__TEXT` 中没有这个属性名。该集合实际包含 `YudiPowerUptime`、`YudiPowerHostUTC`、`YudiPowerGuestUTC`、`YudiBatteryPercent`、`YudiBatteryStatus`。即使缺少完整物理容量，原有[电源接收端](../tools/boot-menu/power-wake/guest.h)也可以发布这些值。
- [增量补丁](../tools/boot-menu/storage/day/office.patch)优先兼容旧实验标量，没有该属性时读取当前五个字段。两次连续查询需一致，电量在 0 至 100 之间，宿主与接收时间之差至多 10 秒，访客时间戳距现在至多 45 秒。只有两次递增的有效开机计时才评估电量。来源更换、时间倒退、读数过期或不完整时重新等待，不把未知当作低电或恢复。老的宿主空间提醒只在旧配套明确给出该指标时生效。
- 原通知逻辑每 15 秒轮询。连续两次正常读数后重新允许同级提醒。通知提交失败会延迟重试，紧急升级可提前。若启动时已低电，取得第二份有效读数之前仍可能没有提示。用户会话退出或系统挂起期间不会强行唤醒设备。

## 构建与复现

在主仓根目录执行。只使用已有源码与本地工具，目标文件需尚不存在。生成器校验旧脚本的完整摘要，在临时目录应用补丁，输出单个可执行文件。若希望核对实际配套，另提供同批离线内核集合及安装器中的解析脚本。未提供时跳过这项字节核对。

```sh
dest="$PWD/out/rec-storage-day-new"
mkdir "$dest"
python3 -IB tools/boot-menu/storage/day/stage.py "$dest/Yudi-Watch.command"
export YUDI_DAY_KC="$PWD/out/rec-desklife-1228/network/kc.bin"
export YUDI_DAY_KC_PARSER="$PWD/out/rec-readydesk-1228/installer/kernel/scripts/fileset_kc.py"
python3 -IB tests/test_fox_storage_day.py -v
```

[七项用例](../tests/test_fox_storage_day.py)采用合成电源属性，经过真实宿主采样器、四条原始输入记录、访客接收代码和模拟 IORegistry，替代 macOS 的时间、桌面、空间及通知调用。没有 `charge_now` 和 `charge_full` 时，在 25%、15%、8%、5%、3% 的放电序列上，原脚本没有提示，候选在 15% 和 5% 各提交一次。另覆盖缺项、重复与冲突读数、恢复后首份旧值、充电、退出、失败重试、旧配套及用户卷同时不足。配套字段和充放电状态文本另与锁定 KC 比对。

本轮生成 `Yudi-Watch.command` 的 SHA-256 为 `bef31730d421be7c926cf37739f1e9edb6195f04219d0d9da177b6aa1d92d3cf`。实机尚需确认普通用户读取权限、实际属性格式、系统通知权限与横幅，以及断开电源后状态变化。请使用模拟阈值验证低电提示，无需耗尽电池或填满文件系统。
