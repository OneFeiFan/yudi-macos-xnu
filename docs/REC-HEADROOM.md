# REC 低内存实验中跳过无人等待的 M2V 预分配

**默认关闭。** 实装 `e7f4e3b6` 保留 8 核和 8 GiB，调整 REC 的干净文件页回收策略后已进入桌面。实机记录的 KGSL `page_alloc_max` 为 2036588544 字节，`page_alloc` 随后回落到 738541568 字节。两者都是该内核的全局计数。这次实验没有替换实装库，不能把该回落算作实验收益。

## 为什么在发请求前处理

先前的 OOM 发生在两个 `metal2vulkan-re` 线程经 KGSL 分配页面时。线程名已截断，分配栈和后台准备线程相符，但无法区分当时是否有资源正在等待，也不能从 `order=0` 推算整个缓冲大小。按需放置和提前准备共用同一线程。在线程中途取消工作，可能丢掉刚有调用者开始等待的任务。

[生成器](../tools/boot-menu/rec-headroom/stage.py)沿用 B13 的 `--fki-loans` 投影，仅改投影中的 [Memory::keep_ahead](../source/xnulinux/gpu/xnu-cpu-metal/src/m2v-vendor-local/crates/metal2vulkan-runtime/src/memory.rs#L3278)。启用时，Linux 宿主跳过 `start(..., None)` 及 `queue(..., false)` 的追加任务。不引入常驻探针或内存阈值轮询。未开启时保留原逻辑。

- `Memory::wait_for` 继续为 `Placement` 和 `Room` 登记等待者，复用在途工作或插队。其他调用者抢先取走结果时，`take_ready` 仍能重新等待。小堆、专用块、同步补块、已提交任务和释放逻辑不变。
- 此实验没有禁止所有预留。创建调用正在等候的 `Room`、每个池的已有空块、着色器缓存和正在使用的资源都不回收。关闭提前准备可能把工作带到后续帧的关键路径。

## 离线复现

需要 Linux、Python 3、支持 Edition 2024 的 rustc 和 [B13 构建输入](GPU-B13.md)。使用 [Metal2Vulkan d9236a8](https://github.com/steelbrain/metal2vulkan/tree/d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5) 的原始 `memory/ready.rs`，保留上游许可证。设置 `M2V_SOURCE` 为该提交的源码根。

~~~sh
export YUDI_READY_RS="$M2V_SOURCE/crates/metal2vulkan-runtime/src/memory/ready.rs"
python3 -IB tests/test_rec_headroom.py -v
~~~

[测试](../tests/test_rec_headroom.py)核对原文件 SHA-256，使用真实等待线程、队列和投影提取的四个方法。[夹具](../tools/boot-menu/rec-headroom/replay.rs)替代 Vulkan 设备、分配器和队列空闲信号。若未提供上游文件且本机无缓存，线程测试跳过，不能据此判定通过。

在本地恢复树 `2b395354` 对应的内存源上已完成两种配置的投影和线程回放，证据在 `out/rec-headroom-1228/worker.log`。原始 `memory.rs` 为 `c7a8dd6c`，投影为 `bbc52e82`。未启用时首次及复用线程各发起一笔 16 MiB 的逻辑申请，启用后两次都被省掉。双等待者、竞争后的再次请求、`Room`、分配失败与重开均通过。测试没有分配真实 GPU 页面。

## 单独构建实验库

以下为后续离线构建入口，本轮未链接完整宿主库。准备已有的固定版本 Git 仓库 `M2V_GIT` 和 [B13 交叉工具链](GPU-B13.md)，Cargo 依赖需已缓存。编译开关只作用于此次显式生成的源码，运行时设置无效。

~~~sh
base=out/rec-headroom-1228
mkdir -p "$base"
work=$(mktemp -d "$base/build.XXXXXXXX")
python3 -IB tools/boot-menu/rec-headroom/stage.py "$work/src" > "$work/source.json"
gpu="$work/src/source/xnulinux/gpu/xnu-m2v-remote"
YUDI_REC_DEFER_AHEAD=1 YUDI_HOST_TARGET=aarch64-unknown-linux-gnu \
  CARGO_NET_OFFLINE=true CARGO_BUILD_JOBS=1 \
  bash "$gpu/build-host.sh" "$work/host" "$(realpath "$M2V_GIT")"
~~~

不安装或覆盖现有 B13。后续先确认候选库实际装入及共享单拷贝，再按项目约定验收完整组合负载。记录同一版本的 KGSL 分配峰值、回落、各渲染进程数量、等待时间和帧间隔。对照组须保持相同内核、访客容量与文件页回收设置。配置未验收时沿用原配套。
