# 映射和释放最小用例

`vk-map-check.c` 使用标准 Vulkan API，创建本进程的 16 KiB 缓冲，完整写入并读回，
检查 `vkMapMemory2KHR`、`vkUnmapMemory2KHR` 的返回值，然后销毁缓冲和设备。
`--receipt-gates` 模式在 connect、allocate、release、finish 四个阶段等待 stdin
中的同名行，便于关联本次访客 PID 和宿主请求。

在具备 Apple SDK 和 Vulkan-Headers 的构建环境中生成 arm64e 客户端：

```sh
xcrun --sdk macosx clang -arch arm64e -std=c11 -Wall -Wextra -Werror \
    -I"$VULKAN_HEADERS" vk-map-check.c "$FRAMEWORKS/libvulkan.1.dylib" \
    -Wl,-rpath,/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks \
    -o vk-map-check
```

客户端使用同轮 bundle 的 loader 和 Turnip。保留构建与签名完成后的文件摘要。
在 yudi 托管开发访客中，按照 [bundle 和缓存配套流程](../../docs/INSTALL-ON-DEVICE.md)
将本客户端作为 `build-guest-trustcache.py` 的额外输入，生成独立测试版本。
该版本的缓存、KC 和模块按启动器清单加载后，再按正常用户会话运行客户端。
Turnip ICD manifest 使用对应 bundle 自带的文件。

宿主采集只读取生产守护进程与 `/dev/xnu-hostcall` 交换的前 40 字节消息头。
使用 `strace -ttt -xx -s 40 -P /dev/xnu-hostcall -e trace=read,write`，
并核对该守护进程的 PID、starttime、本次会话和 KC 摘要。阶段时间取自 Android
realtime，采集必须先于客户端启动并持续到退出。输出直接送入核对程序：

```sh
python3 verify-host-receipt.py windows.json guest-output.txt < host-headers.trace
```

`windows.json` 记录 begin、connect、allocate、release、finish、end 的秒数，
transport 为 `xnu-hostcall`，并包含 session、kc_sha256、guest_pid、host_starttime。
核对程序要求应用读回全部 16384 字节且 MAP、UNMAP 均成功，目标连接的实际宿主
MAP 和 UNMAP 回执配对，显式解除映射早于关闭连接。驱动枚举时可以关闭一个探测连接
再复用它的数字 client ID；核对按 OPEN 到 CLOSE 的世代归属。记录有歧义、缺回复、
复用世代不匹配或后台连接重叠时结果为 INCOMPLETE。

普通 API 返回 PASS 和宿主回执 PASS 共同构成这一最小用例的验收。
后续组合压力与锁屏验收见 [VALIDATION](../../docs/VALIDATION.md)。

## 区分连续映射与四段散页

对 [上游移植候选](../../docs/UPSTREAM-PORTS.md) 启用同一会话的宿主守护进程详细日志，保留原始 stderr。沿用上面的客户端输出和宿主消息头。

```sh
python3 verify-host-receipt.py windows.json guest-output.txt \
    --alias-host-log daemon.stderr < host-headers.trace
```

额外检查要求唯一一条 `YUDI_ALIAS_MAP` 对应同一 MAP 序号、客户、映射 ID、句柄和 16384 字节，且物理范围数恰好为 4。返回 `alias_frames=4` 和 `physical_runs=4` 表示本次请求经过四个不相邻的 4 KiB 页。分配到连续页、部分连续页或缺日志时，这项检查为 `INCOMPLETE`，仍可单独判定常规映射用例。字节校验来自访客读回，宿主回执只能证明映射与释放，不能证明 GPU 已经消费了这些字节。

## 第 33 个 GPU 上下文

这个用例只连接单独启动的测试守护进程。它在一个私有 Unix socket 上发送
OPEN、CONTEXT_INIT 和 CLOSE，不打开访客 hostcall，不申请视频缓冲，也不提交图形命令。
在有 KGSL 和 Python 3 的 ARM64 Linux 环境下指定候选运行目录和本脚本路径。
启动时可能需要数秒分配虚拟地址空间。

```sh
set -eu
: "${RUNTIME:?}" "${CONTEXT33:?}"
work=$(mktemp -d)
sock="$work/renderer.sock"
loader="$RUNTIME/lib/ld-linux-aarch64.so.1"
CROSVM_KGSL_DIAG=1 "$loader" --library-path "$RUNTIME/lib" \
    "$RUNTIME/bin/vgpu-daemon-m2v-fence" --socket "$sock" -v >"$work/host.log" 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true' EXIT
for i in $(seq 1 60); do
    if test -S "$sock"; then break; fi
    kill -0 "$pid" || break
    sleep 1
done
grep 'KGSL_DIAG va-slices=' "$work/host.log"
python3 "$CONTEXT33" "$sock"
```

在 yudi 的 Adreno 725 上，日志给出实际分区数、每区字节数和为导入检查的剩余地址范围。
成功时先看到 33 个同时存活的上下文，再看到最后一个关闭后重开，最后收到全部关闭回执。
32 个分区已占满时，旧版本的第 33 个 OPEN 也可以成功，但随后 CONTEXT_INIT 返回 12。
排查时要覆盖客户端启动前后的宿主记录，单独统计物理内存池拒绝次数。
