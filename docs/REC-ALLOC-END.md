# 独立模式分配差额诊断

本页分析早期按需分配的上限。[当前实机](CURRENT.md#26b123-开发基线)使用独占连续池。

[八核桌面](REC-CAPACITY.md)的分配目标比实收多 2048 MiB。旧版只能读到段数、拥有量和物理跨度。后续两套可选构建均已在 16 GB 平板上进入桌面，分配目标变为 8960 MiB，实收仍为 7936 MiB。默认包未改。详见[实机对照和复现](REC-ALLOC-READBACK.md#实机对照)。

## 记录申请结束的原因

在仓库根目录准备[无线配套](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-WIFI-LIFECYCLE.md)的宿主模块构建目录 `MODULE_BUILD`、对应内核构建输出 `KERNEL_OUT` 和原本机安装器目录 `INSTALLER`。首个目录应含单份 `build.*/xnulinux/xnu-ko/scan-host.h`。使用 LLVM 14 及原构建依赖。不要使用不同的 Android 内核符号表。

~~~sh
python3 -IB tests/test_rec_fki_trace.py -v
mkdir -p out
python3 -IB tools/boot-menu/memory/trace-alloc.py \
  "$MODULE_BUILD" "$KERNEL_OUT" "$INSTALLER" out/fki-diagnostic
~~~

[构建器](../tools/boot-menu/memory/trace-alloc.py)先从相同输入重建实际装载的 `rec-wlan/xnu.ko`，逐字节核对。只在临时构建树加[单条摘要](../tools/boot-menu/memory/trace-alloc.patch)，从相同配套生成 `xnu-diagnostic.ko` 和 `receipt.json`。本轮原件为 `16f98f36`，诊断件为 `0981d9a0`。用 [trace-kit.py](../tools/boot-menu/memory/trace-kit.py) 生成独立安装器，核对三份关联记录和整包摘要。不得单独覆盖已安装模块。

摘要 `YUDI_FKI_END1` 仅在分配循环结束后输出一次。参数预检失败不会进入循环。按本次启动标记截取，排除同一次 Linux 启动中先前访客的输出。每档 `s512`、`s256`、`s128`、`s64` 依次为尝试、接纳、返回 ENOMEM 的次数。最低空闲量按原来的采样点计算。拒绝块大小、与第一段的间隔、拟议跨度均用 KiB，不输出物理地址。`rc=0` 时 `held_mib` 是第一阶段接纳量。启用小块补充后还需核对 `YUDI_FKI_TAIL1`。失败时记的是回收前数量。它仍需与访客读数对照。

| stop | 下一步 |
| --- | --- |
| goal | 达到目标，核对访客读数 |
| oom64 | 最小档也未申请成功，核对连续页可用性 |
| low_boot | 低地址段不足以容纳引导数据和初始页表。区分是否紧邻以及新跨度是否过大 |
| reserve / below_unit | 宿主余量触线或不足以再申请一段 |
| run_limit | 已接纳 64 段仍差容量 |
| allocator / insert / guard_after / layout | 分配接口失败、段有冲突、申请后余量不足或最终布局不合格。先核对错误与回收记录 |

[11 组模拟](../tests/test_rec_fki_trace.py)比较两份实际 C 分配器的请求序列、采样次数、返回值、段数、总量、跨度和释放顺序。无洞布局能取得 9984 MiB。仅看 16 段、7936 MiB 和跨度无法区分最小档失败、低地址保护和短时余量不足。同一场启动用 [end.py](../tools/boot-menu/memory/end.py) 核对宿主与访客。

## 闲置盘的文件缓存

一次性维护工具与启动参数 `--rec-cache` 相互独立。后者只处理渲染库调试页。工作盘操作仅用于[确认同次正常退出](REC-CPU-EXIT.md)的独立模式，不能用于运行中、异常退出、待升级或备用盘。先保留上一版启动项与待恢复件。

~~~sh
python3 -IB tests/test_rec_idle_memory.py -v
mkdir -m 700 out/idle-memory
for name in residency release-idle; do
  aarch64-linux-gnu-gcc -std=c11 -Wall -Wextra -Werror -Os -static -s \
    "tools/boot-menu/memory/$name.c" -o "out/idle-memory/$name"
done
sha256sum out/idle-memory/*
~~~

[驻留检测](../tools/boot-menu/memory/residency.c)仅查询页面驻留，不读取盘内文件。[回收工具](../tools/boot-menu/memory/release-idle.c)以只读方式打开唯一匹配的工作盘，核对设备目录、模块、切换锁、文件系统、权限、链接数、标识、长度和文件锁，只向 Linux 提出文件缓存回收建议。不会回收整个系统的缓存。内核不保证释放所有页面。

实机使用这两个程序加当次会话的核对命令。[after-return.sh](../tools/boot-menu/memory/after-return.sh) 已在两次八核正常退出后使用。闲置工作盘驻留分别由 2482760、2499180 KiB 降为零，盘标识和元数据保持一致。将两个已核对的程序和入口放在同一受控目录，在已解密橙狐中从该目录执行 `sh after-return.sh "$LAUNCHER_SHA256" "$SESSION"`。两个值来自已确认正常退出的同一次记录，须与仍被选中的版本匹配。仅由一个操作方执行。若检查失败，保留现场，不绕过检查，不强制卸载。查看前后驻留和空闲量，避免依据文件大小推算收益。
