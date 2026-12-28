# 从公开源码生成安装器的 16 个衍生文件

[生成器](../tools/boot-menu/rebuild/derived/build.py) 针对 `rec-session-safe-1228` 安装器中的脚本、头文件和版本锁。这一步不需要访客固件、工作盘、设备信息或历史构建目录。输出不包含 Boot、橙狐、无线程序和访客 KC，也不执行安装。

在主仓根目录使用 Python 3.10 以上版本和 LF 源码。仅需标准库。命令行打印安装器相对路径与完整 SHA-256。

```sh
python3 -IB tools/boot-menu/rebuild/derived/build.py
python3 -IB tests/test_rec_derived.py -v
```

安装器组装时可直接接收字节。返回的键从安装器根目录起算，没有 `./` 前缀。生成器不负责设置文件权限，组装时沿用目标文件模式。

```python
import runpy

files = runpy.run_path('tools/boot-menu/rebuild/derived/build.py')['render']()
assert files['select-kit.sh'] == files['rec/tools/installer/select-kit.sh']
```

## 来源与版本边界

| 安装器中的项目 | 数量 | 生成方式 |
| --- | ---: | --- |
| 两份 `select-kit.sh` | 2 | 调用 [选择和恢复保护](../tools/boot-menu/restore-safety/stage.py) |
| `device-launch/boot-probe.sh` | 1 | 调用 [FIT1 启动检查](../tools/boot-menu/memory/fit/start/kit.py) |
| `power-wake/host.h` | 1 | 调用 [唤醒采样投影](../tools/boot-menu/power-wake/workday/stage.py) |
| `joint.lock.json`、5 份无线菜单锁、下一版桌面锁与检查器 | 8 | 组合主仓现有的供电、无线和桌面定义及[固定构建摘要](../tools/boot-menu/rebuild/derived/profiles.json)，校验器沿用 [原生菜单规则](../tools/boot-menu/wifi/queue/next/kit.py) |
| `power-wake/pair.py`、`rec-local.py`、`wifi/switch/menu/release.py`、`device-launch/bind-candidate.py` | 4 | 对固定源码应用 [14 段行级增量](../tools/boot-menu/rebuild/derived/edits.json)，每段保存原文件起始行号、删除行数和替换文本 |

[输入清单](../tools/boot-menu/rebuild/derived/inputs.json) 锁定 36 个公开依赖，包含现有生成器加载的脚本。依赖内容或路径不符会拒绝执行。[输出清单](../tools/boot-menu/rebuild/derived/expected.json) 对 16 个文件逐项核对，清单自身的 SHA-256 为 `6e7f3733f3230878c67709e90b96e2e86b0d78886f6f462a6b3beae702d4ed39`。升级时需从同版配套重新核对差异和两端摘要，不应只更新校验值。

## 验收

[离线测试](../tests/test_rec_derived.py) 在临时目录仅放入 36 个公开依赖和 5 个生成器文件，按清单核对所有输出，拒绝选择脚本被改变或新菜单错配启动器的情况。默认跳过实物对照。已有该版安装器时，可选以下命令比较逐文件原始字节。

```sh
YUDI_DERIVED_REFERENCE=out/rec-session-safe-1228/candidate/installer \
  python3 -IB tests/test_rec_derived.py -v
```

本次实物对照 16 项全部相等。`out/rec-derived-1228/` 保存 `reference.json`、`rendered.json` 和 `test.log`。临时复现目录已清理。此次验证范围仅限上表列出的内容。
