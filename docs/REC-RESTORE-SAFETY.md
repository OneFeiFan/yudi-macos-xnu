# 防止恢复到首帧前失败的版本

以下保护规则对应旧版选择器。当前启动与回退包见[开发基线](CURRENT.md#26b123-开发基线)。

**当前设备若仍使用 [b547db48 的原始配套](REC-COMPLETE.md)，请不要点击“恢复上一启动项”。** 该项记录的是首帧前退出的 `710b9aac`。本页的保护已通过离线演练，只有装入配套选择器才会生效。旧橙狐、新打包目录中的文件和已刷入的版本可能不同。

## 普通选择与恢复

[生成器](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/restore-safety/stage.py)对一次已确认的失败使用启动器完整 SHA-256 匹配。只显示前 16 位的菜单仍按完整摘要判断。不会因为另一版本号相似、使用相同 KC、低电量、空间不足、关机失败或缺少回执而拒绝它。最后一次 `YUDI_REC1` 只供诊断，它不参与授权或判坏。

- 重新链接过的橙狐不会为该目标启用滑动确认。原来的“恢复上一启动项”页面显示无可核实的目标，不会自行换成更早版本。处在故障项时也不能用这个版本写入新的 Android 一次性启动请求。
- 配套的 `select-kit.sh` 与 `/system/bin/yudi-select.sh` 在原有选择锁内拒绝直接选择和两种普通回退，输出 `YUDI_SELECTION_REFUSED known-failed-launcher`。若当前项本身已坏，仍可恢复到已核实的有效上一项。不会为检查失败版本调用它的 `start.sh`。
- 普通选择先同步原选择文件、保存记录的目录与运行根目录，再同步候选配置并原子替换 `active.conf`。恢复也会在替换前同步新配置，替换后同步运行根目录。橙狐使用现有 Toybox `fsync`。全程无全盘同步。
- 若出现 `YUDI_SELECTION_UNCONFIRMED check-active-and-history`，按**尚未确认**处理。发布前失败时原选择不变，发布后的目录同步失败可能已改变可见选择。先核对 `active.conf` 和保存记录，保留两套包。不要自动再次滑动或启动。

## 从 b547db48 显式恢复至 1b570cd7

仅适用于已有的两段记录 `b547db48 → 710b9aac → 1b570cd7`。该操作不放在普通滑动菜单里。不能传入另一个“中间版”跳过正常版本。脚本不改动盘内数据、不写分区、不启动访客，也不处理挂起的升级或异常停机。

1. 先确认访客确实已停止，备份、三个版本的配套和两条原始 `before.conf` 均完整。不可清理 `710b9aac` 的启动器文件，它的摘要仍用于确认中间项身份。
2. **保持原选择 b547db48 不变**，先按本机已核实的恢复流程恢复 A 槽原 Boot `4a478ef8` 和橙狐 `917d5ad6`，进入旧橙狐并解锁主用户数据。中间不要启动 macOS。现有原始橙狐不含新命令，需要独立提供已核对的新选择脚本。不能在旧镜像里覆盖 `/system/bin/yudi-select.sh`，旧包也绑定了该文件。
3. 在受控的维护目录中验证生成器输出的 `select-kit.sh` 完整 SHA-256。仅在上述条件全部成立时，使用这份外置脚本。运行包身份可从三份各自核实过的 `candidate.conf` 取得。下列参数依次为**当前、失败和目标**的完整 `launcher_sha256`，均取自 [stage.py](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/restore-safety/stage.py) 的 `CURRENT`、`FAILED`、`OLD`。不要把包文件摘要、KC 或短版本号传入。

```sh
sh ./select-kit.sh restore-past-failed "$CURRENT" "$FAILED" "$OLD"
```

4. 只有 `YUDI_SELECTION_OK rescue`、默认项确认为 `1b570cd7`、原机 `sh /system/bin/yudi-recovery.sh check` 返回 `YUDI_RECOVERY_CHECKED` 后，才考虑重新启动该版本。若结果不一致，保持现场并核查旧镜像、内核和记录。不要通过手改 `active.conf` 或删除选择记录处理。

[维护分支](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/restore-safety/rescue.sh.in)在同一把锁下确认当前选择及两条历史边，核实 A 槽两个镜像、运行内核 notes 和旧 REC 脚本。原版 `1b570cd7` 早于 FIT1 启动检查，单靠它的启动预检不足以判断当前 Boot 是否正确。再核实工作盘、应用载荷、信任缓存、系统和图形设置未变，目标确实通过旧 REC 预检。最后只发布一次目标配置，保留两段旧记录。后续若再次选择被保留旧记录占用的同一版本，原选择器会拒绝覆盖不同历史，需先核对记录。

## 构建与验收

直接从干净源码运行，无需设备或私有输入。依赖 Python 3、C++14 编译器、常见 Linux 命令及 `flock`。生成目录必须是新目录。

```sh
python3 -IB tests/test_rec_restore_safety.py -v
python3 -IB tools/boot-menu/restore-safety/stage.py out/restore-guard
```

[基础用例](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tests/test_rec_restore_safety.py)用合成运行项复现旧版误恢复。新实现覆盖真实 GUI 确认处理函数、相同前缀不同完整摘要、原选择恢复、忙碌和历史异常、错误启动配套、同步失败，以及单次切换。合成用例仅替换路径、设备属性、所有者及摘要输入，使用实际文件同步。

[私有演练](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tests/test_rec_restore_safety_live.py)另需同批三个归档、旧 Boot 和原 REC 镜像、`bwrap`、`lz4`、BusyBox 及可用的非特权命名空间。在主仓运行 `python3 -IB tests/test_rec_restore_safety_live.py`。演练使用归档中真实的启动器与原 REC 脚本，失败包只取 `start.sh` 作数据，测试夹具拦截并记录任何执行它的尝试。块设备用只读镜像代替，工作盘为合成文件，属性、磁盘身份、系统节点与部分 Android 命令由夹具提供。演练拒绝了错误内核和直接恢复失败项，单步恢复到原版后旧 REC 预检通过。旧记录的内容与 inode 均保留。没有证明实机刷写、掉电持久性或重启结果。

## 装配边界

- `stage.py NEW_DIR --installer out/rec-complete-1228/family/installer` 可从既有安装器生成同一投影。原选择器摘要 `46aee03d`，新文件 `fc751b2e6d694a247401f2e15ead24c8203bf6d368f628139669dc316457ed6f`。头文件从 `40db096a` 生成 `164fde19`。`header(source)` 也接受已经合入选择文件功能的 `c3cb4d99`。未知输入拒绝。
- [安装构建](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/scripts/install-kit.sh)和 [REC 打包](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tools/boot-menu/package-pair.py)分别放置安装器顶层和 `rec/tools/installer/` 的脚本。需要同步更新两处和安装清单。由 [prepare-kit.py](../tools/prepare-kit.py) 重建 `recovery.sh` 绑定的控制文件摘要，避免直接替换封存包中的脚本。
- [橙狐构建](../tools/boot-menu/recovery-kit.py)复制选择器到 ramdisk。仅更新这个执行端可以阻止旧菜单实际切换，旧版界面可能仍允许发起请求。完整界面保护还需将 `header(source)` 结果交给 [菜单生成器](../tools/boot-menu/prepare.py)，重新链接橙狐并核对 REC 和运行包配套。源模板保持原样，旧版磁盘扩容投影仍使用原固定摘要。
