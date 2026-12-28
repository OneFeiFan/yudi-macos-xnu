# 关机取证专用运行包

本机配套沿用 `1b570cd7` 已使用的工作盘绑定、八核、FKI 模块和 `917d5ad6` 橙狐。只用于普通独立启动的关机取证。已在电脑离线构建和重放，尚未在设备上安装、切换、运行或恢复。此版保留原有 panic，关机仍可能失败。

| 产物 | 本地标识 |
| --- | --- |
| 原选择与回退来源 | `out/rec-fki-timing-1228/paired/prepared`，启动器 `1b570cd7e1852319` |
| 取证内核与 KC | `out/rec-halt-next-1228/paired`，K27 `3ca165c7`，KC `e596d7a0` |
| 独立运行包 | `out/rec-halt-kit-1228/candidate/prepared/kit-8134057cd16c4842.tar.gz` |
| 运行包 SHA-256 | `29b2f6847c212af20d90ff70343b001d87358290ba14625fdb7461ca60418bee` |
| 诊断选择 | `8134057cd16c4842ee67889403fe4488b4cd2131b8731b88379a63a9acaf33ed` |
| 清单与验证 | `out/rec-halt-kit-1228/candidate/runtime.json`、`build.log`、`replay.log`、`test.log`、`ux.json` |

## 装配与边界

[装配入口](../tools/boot-menu/cpu-core/halt/kit/runtime.py)先调用原版安装器核对源清单、原完整包与橙狐的 18 项依赖，再核对[诊断配套](REC-HALT-TRACE.md)的内核、KC、回执及实际执行代码。KC 已含配套 K27，原宿主以 `image=kc.bin` 加载它，无需额外把独立 Mach-O 放入运行包。原包的 82 个普通文件、目录、权限、属主与组逐项匹配，归档时间归零。仅以下五项内容改变。

- `firmware/kc.bin` 切换为配对的诊断 KC。
- `boot-probe.sh` 只更新原有 KC 摘要。`start-main.sh` 的加载方式、CPU 参数、内存、无线及关机流程保留。
- `REC-INPUT.json` 记录取证身份、父版本及明确不支持的双热点入口。旧版双热点授权不会跟随本次诊断选择。
- `sha256.installed` 和 `start.sh` 按已有链路更新摘要，覆盖全部 80 个运行文件。系统镜像、工作盘、客体应用、信任缓存、启动分区及两份选择脚本保持原样。

原橙狐的普通 `check` 和 `run` 会执行所选版本的 `start.sh --check recovery`。双热点专用 `switch-check` 和 `switch-run` 在此之前要求 KC 为 `65cd6ba2`，会拒绝新 KC。标准双热点整包校验同样会拒绝该诊断版，保留这一行为。不要以旧回执、旧票据或其他机型的运行包代替。本次不含双热点功能验收，也不代表原生无线已修复。

这份运行包包含私有设备和工作盘绑定。不要发布，不可跨盘复用。仅使用成对的原件与取证件。将来须先确认旧版仍可恢复、原选择确为 `1b570cd7`、所有访客和模块已正常退出，且原盘身份、空间和设备预检正常，再由负责实机的会话决定是否切换。原选择器会在切换前保存当前选择，恢复时会再次核对旧版、同盘和宿主条件。若已发生 panic，离线测试不能证明仍可立即恢复，必须先确认设备和工作盘状态。

## 本机复现

在唯一主仓根执行。保留上述配套、`out/rec-airfix-1228/native/image`、对应原安装器和 [K27 取证依赖](REC-HALT-TRACE.md)。生成时目标必须为 `out/rec-halt-kit-1228` 下未占用的直接子目录。工具只在电脑上校验或生成离线包。二进制依赖本机历史材料、Python 3.10、gzip、LZ4 及所用工具链，归档摘要有变即拒绝。旧现场分析还需要 Python Capstone。

```sh
d=tools/boot-menu/cpu-core/halt/kit
o=out/rec-halt-kit-1228
nice -n 18 python3 -IB "$d/runtime.py" --check "$o/candidate"
nice -n 18 python3 -IB "$d/runtime.py" "$o/fresh"
diff -qr "$o/candidate" "$o/fresh"
nice -n 18 python3 -IB tests/test_rec_halt_kit.py -v
nice -n 18 python3 -B "$d/causality.py"
```

两个独立输出的归档、控制脚本、配置与回执逐字节相同。[四组用例](../tests/test_rec_halt_kit.py)覆盖五项精确差异、十种错配及异常权限、双热点旧票拒绝、选择与恢复。测试仅在私有临时目录内使用两个已固定归档，运行原 `start.sh --check`、原启动器校验及选择器的保存和恢复逻辑。把 Android 属性、属主及设备路径投影至测试目录，模拟尚不可用的宿主预检结果。忙碌时切换失败仍保留原选择，恢复失败仍保留回退，成功恢复后 `active.conf` 与原版一致。未执行设备端 `stage`、硬件预检或实际关机。

## 旧现场能排除什么

[指令核对](../tools/boot-menu/cpu-core/halt/kit/causality.py)仅使用 [旧现场](REC-HALT.md) 的脱敏记录和 `65cd6ba2` 的符号、指令。该次发生故障的宿主包是 `fd25f84d`。本次 `1b570cd7` 沿用同一旧 KC，但宿主内存分配有所不同，不能推断必然复现。

- 旧栈 `handle_user_abort + 768` 返回点对应末尾的 `exception_triage`。只有确认走了该函数的直接 `vm_fault` 分支，才能排除返回 0、14、5 和 57。前两种正常返回，5 会先 panic，57 进入另一条致命异常处理。
- 对普通 `EXC_BAD_ACCESS`，旧 KC 的 `machine_exception` 返回 0，`handle_ux_exception` 对 `KERN_INVALID_ADDRESS` 生成 SIGSEGV 11，其他码先生成 SIGBUS 10，栈范围内的部分保护错误另会改成 SIGSEGV。若本次致命信号确由这次普通异常同步投递，仅用无效地址码 1 解释不通。
- 旧日志未建立异常与信号的一对一关系。不能从 SIGBUS 10 推出 `vm_fault=10`，也不能认定 APFS、磁盘或 AST 是根因。下一次必须结合 `F` 与 `R` 的线程、阶段、实际返回码和 APC 状态判读。见[记录接口](REC-HALT-TRACE.md#现场接口)。
