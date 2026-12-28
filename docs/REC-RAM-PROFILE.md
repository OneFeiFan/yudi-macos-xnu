# 独立桌面启动前的内存检查

本页保留单项开发记录。后续进展见[独立桌面 6e4ab088](REC-JOINT-HOME.md)。本机已用新版维护脚本通过预检。预算会随空闲内存变化，实际可用内存待启动后核对。

本工具只读，适用于 [e7f4e3b6 独立桌面](REC-JOINT-DAY.md)。当前提供离线生成器及接入接口。已发布的菜单和安装器尚未调用它。检查通过只表示这一次的内存预算允许尝试启动。实际取得的内存以 FKI 回执和访客读回为准。

| 标称容量 | 用户应看到的结果 |
| --- | --- |
| 8 GB | 此版未支持独立桌面。系统总内存不足时明确提示，重试或清缓存无法跨过总量限制。即使合成数据勉强达到门槛，小容量设备也不会显示可启动。 |
| 12 GB | 按当前空闲量计算，显示目标或实际差额，标明未实机验收。 |
| 16 GB | 仅这一档有真机桌面记录。本次实测取得 8 GiB，其他启动可能不同。 |

## 接入与使用

在主仓根目录生成脚本。若有验收版本的私有运行归档，可在生成时再加 `--verify PATH/kit-e7f4e3b6711cd2d8.tar.gz`。生成器只读归档，核对整包、启动器、实际 FKI 预算、回收检查与引导参数。

```sh
python3 -B tools/boot-menu/ram-profile/profile.py > out/yudi-ram-profile.sh
```

- **橙狐菜单**应先验证当前发行包及完整启动器 SHA 与生成器的 `LAUNCHER` 相同，再在已解密、访客未启动时运行 `sh /system/bin/yudi-ram-profile.sh`。脚本需随配套镜像纳入校验。保留原有选择、签名验证、启动前复检和恢复逻辑。非零时保留安卓入口，显示提示。预算通过后不要跳过正常启动前的再计算。
- **文字模式**在已配套的橙狐中直接运行同一条命令，中文说明写到 stderr，stdout 仅一行 `YUDI_REC_RAM_V1`。未内置时，电脑可用 `adb -s SERIAL shell -T sh < out/yudi-ram-profile.sh`。在安卓桌面运行会拒绝。不要拿安卓的空闲量替代橙狐。
- **电脑安装器**用同一生成器传入 shell-v2，无需写设备。调用方须先核对目标包，且仅使用当次子进程响应。脚本中的短版本号用于识别输出，不替代完整摘要。传输异常或解析错误均不能视作通过。

```python
import runpy, subprocess
api = runpy.run_path("tools/boot-menu/ram-profile/profile.py")
api["verify"](archive)  # 本机将要使用的配套运行归档
result = subprocess.run([adb, "-s", serial, "shell", "-T", "sh"],
                        input=api["generate"]().encode(), capture_output=True, timeout=15)
report = api["parse_reply"](result.stdout, result.returncode)
print(result.stderr.decode(errors="replace"))
allow_attempt = report["code"] == 0
```

| 退出码 | 含义与处理 |
| --- | --- |
| 0 | 预算允许尝试，显示 `target_mib`，不要承诺能进入桌面 |
| 20 | Linux 管理的总量已低于最低门槛，当前配置无法启动 |
| 21 | 此刻空闲不足，显示 `short_kib`，关闭额外任务后可再次检查 |
| 22 | 设备、解密、固定预留、CPU 在线状态或 FKI 读数不符 |
| 23 | 无法可靠读取内存信息，或内存回收设置不匹配 |
| 24 | 总量未超过 8 GiB，即便算术上勉强可行也不标可用 |

## 预算怎么算

计算直接引用 `tools/device-launch/fki-budget.sh` 和 `tools/boot-menu/joint-day/guard.py` 的正式代码。沿用八核、无固定预留、无交换、工作集保护开启、匿名页下限 15%、文件页低水位 0%、干净页下限 15% 或 0% 的前提。预检不会写 sysctl，也不要求在显示套接字建立前运行真正的回收处理。

1. 宿主保护取 4,096 MiB 和 3,072 MiB 加上向上取整的空闲 CMA 两者中较大值。另留 256 MiB。只计 `MemFree`，不把 `MemAvailable` 或缓存当可立即交出的页。
2. 剩余量向下取整到 256 MiB，最多 9,216 MiB。当前引导负载为 94,846,976 字节，按 64 MiB 向下取整后占 64 MiB。传入的 `ram_mb` 为目标减 64，须至少 3,072 MiB。因此最低目标是 3,328 MiB，最低空闲是 7,680 MiB。若空闲 CMA 为 1,536 MiB，最低空闲增为 8,192 MiB。
3. 12 GB 模拟样本总量 11,520 MiB、空闲 9,000 MiB、空闲 CMA 不超过 1,024 MiB，可提出 4,608 MiB 目标。16 GB 真机样本空闲 13,093,656 KiB、CMA 空闲 677,152 KiB，得出 `target_mib=8192 ram_mb=8128`。

运行 `python3 -B tests/test_rec_ram_profile.py -v` 进行离线回放。测试覆盖真实参数、容量不足、CMA 与 1 KiB 边界、异常配置、旧回执及缺失字段。小容量验证只用了模拟输入，没有修改已部署系统或重新跑压力测试。撤销接入时恢复原配套启动包和调用点即可，预检没有常驻程序、数据写入或持久设置。
