# 高通 VIDC 单帧和连续解码试验

只用合成的 640×384 四色阶样本。离线需要 AArch64 Linux 交叉编译器、Python 3、带 x265 的 FFmpeg 和 heif-enc。在主仓使用新的输出目录。

~~~sh
here="$PWD/tools/bench/vidc"
bash "$here/build.sh" "$W"
(cd "$W" && python3 -IB "$here/heic.py")
~~~

只在已获授权、已独立加载匹配驱动的宿主环境测试。确认解码节点后使用，设备号以当次枚举为准。此工具不加载或卸载模块。

~~~sh
./vidc-test /dev/video32
./vidc-test /dev/video32 test.hevc
./vidc-test /dev/video32 image.annexb heic
~~~

2027-01-01，FKI 915b3222d 与 A 槽原厂 msm_video.ko 67a43d08，在橙狐中分别使用 HEVC、HEIC 输入。首个序列变更后收到空 LAST，重建 CAPTURE 队列后均返回 368640 字节 NV12，每帧亮度 240/240。为填充输入队列会重复提交同一访问单元。只校验首个有效帧的亮度，不涵盖连续播放、分块 HEIC、HDR 或 macOS 图像解码接口。

**禁止沿用热卸载流程。** 关闭设备后卸载模块出现 `Trying to free already-free IRQ 251` 和 `msm_vidc_remove: invalid core`。已停止测试并重启橙狐清除试载状态。该驱动保持在桌面包之外。

## macOS 联合探针

2027-01-01，26B123，`kit-880251d57b0e5121`。访客和宿主共享平板内部的 en0 与 xnu0 链路。工具只绑定 xnu0 的 IPv6 链路本地地址，不需要外部网络。系统图形驱动、KC 和启动包不变。

| 样本 | 宿主输入 | 访客结果 | 单次请求至收到完整帧 |
| --- | ---: | --- | ---: |
| HEVC 单帧 | 3,016 B | NV12 640×384 | 83.167 ms |
| HEIC 单图 | 1,457 B | NV12 640×384 | 39.651 ms |

访客从单图容器提取参数集和图像，宿主只允许与合成样本逐字节相同的输入进入 VIDC。每次请求单独打开解码器，连同取帧和网络传输一起计时。每次收到 368,640 字节，复制到 Core Video 的双平面像素缓冲后分别校验 240 个 Y 点和 120 组 UV。直接找固件返回 -2 后由 ueventd 从 /vendor/firmware 装入，记录用时 1 ms。服务正常退出，原厂模块保持加载至正常重启。

当前试验只验证指定样本的往返。HEIC 失败时尝试由 ImageIO 打开并保留失败状态。系统设置、Safari、VideoToolbox 和通用 ImageIO 仍走原路径。下文的多帧客户端单独验证会话复用和传输。

### 从主仓构建

准备 [Metal 构建环境](../../gpu-native/launch/README.md)、LLVM 21、Linux OpenSSL 开发头、AArch64 交叉编译器、上方的合成样本目录 `W`。使用全新的 `OUT`，`TURNIP` 和 `INPUTS` 指向约定的 TurnipMetal 源码及本地依赖。已有匹配的构建可作为 metal-local.sh 的第四个参数。

~~~sh
mkdir -m700 "$OUT"
g=tools/gpu-native
YUDI_STAGE_CACHE=1 YUDI_METAL_CANDIDATE=1 JOBS=12 bash "$g/build/metal-local.sh" "$OUT/driver" "$TURNIP" "$INPUTS"
bash "$g/tests/cache-probe.sh" "$OUT/driver" "$OUT/probe"
bash tools/bench/vidc/pair.sh "$W" "$OUT/probe" "$OUT/pair"
~~~

`pair.sh` 自动跑仅绑定本机回环的模拟传输，含截断、长度异常、错误像素检查。只将 `pair` 中的 yudi-bridge、test.hevc、image.annexb 和 guest.tgz 送入私有测试目录，核对 sha256。不要把回放程序或候选图形驱动装进桌面。试载模块需要独立授权，脚本不自动操作模块。

1. 宿主执行 `./yudi-bridge deliver "$ADDR"`，ADDR 为 xnu0 本轮链路本地 IPv6 地址，不带接口后缀。访客在新建私有目录接收 `nc -6 -d -w 8 "$ADDR%en0" 43790 > guest.tgz`。核对电脑端归档摘要后解包并验证两个二进制的代码签名。
2. 访客以普通用户在该目录运行 `./cache-probe build && ./cache-probe reuse`。确认 PID 不同、原生结果摘要相同、第二次 disk=1 且 builds=0。探针直接使用候选的 LocalCompiler 和现用编译插件，不向 GPU 提交任务。
3. 在加载匹配的驱动且解码器为 /dev/video32 时，宿主执行 `./yudi-bridge decode "$ADDR"`。访客运行 `./guest-decode "$ADDR" en0`。两次请求后服务自动退出。以宿主两条 YUDI_BRIDGE 和访客两条 YUDI_FRAME 共同确认成功。

### 原生编译缓存的范围

缓存位于普通用户的 Darwin 缓存目录，按可执行文件路径、芯片、编译器与 ABI 身份、完整编译参数、依赖库和 AIR 区分。最多 512 个槽，每项不超过 256 KiB。保留原进程内 NSCache，文件不可用、哈希或结构不合时正常编译。文件发布采用非阻塞互斥和原子替换。校验用于检测内容损坏，不提供针对同一用户恶意写入的认证。启用系统驱动前还要评估沙盒内的持久化权限、共享范围、锁内 I/O 和真实应用的命中率。

同一计算样本在新路径首次构建耗时 5.677 ms，其中编译调用 3.343 ms。另一个进程读回同一份 4,493 字节结果耗时 1.654 ms，未调用本地编译。只测量独立程序的首次请求，不含程序启动、系统 Metal 前端或绘制。以上时间仅对应独立样本。正式驱动的构建和跨进程统计见[驱动更新](../../gpu-native/launch/README.md#更新现有直显桌面的编译缓存)。

### 单会话多帧和 macOS 客户端

`session` 使用与上文相同的工具链，另需导出 SDK、PREFIX 和 SIGN（macOS SDK、交叉链接器前缀和 rcodesign 路径）。S 指向尚不存在的本地目录。

~~~sh
python3 -IB tools/bench/vidc/session/fixtures.py "$S"
bash tools/bench/vidc/session/build.sh "$S"
~~~

只在独立测试目录运行。宿主使用本轮 `vidc-stream`、16 个 `.bin` 文件和上文的 `yudi-bridge`，通过同一投递步骤接收本轮 `guest.tgz`。分别按 `sha256` 核对宿主文件和访客归档，访客先核签。已获授权且模块就绪时，宿主执行 `./vidc-stream "$ADDR"`，出现 `YUDI_SESSION_READY` 后访客执行 `./me-client "$ADDR" en0`。完成后进程退出，不卸载原厂模块。

2027-01-01，原厂模块 `67a43d08`，两组各复用 2 次输入槽。计时从首个压缩样本提交开始，含初始排队、设备初始化和往返。两组使用不同样本，不能用单帧试验的耗时直接计算加速比。

| 输入 | 打开次数 | 像素抽检通过 | 首帧 | 8 帧总耗时 |
| --- | ---: | ---: | ---: | ---: |
| HEVC 独立帧 | 1 | 8/8 | 30.816 ms | 91.447 ms |
| HEIC 图像 | 1 | 8/8 | 28.463 ms | 96.667 ms |

系统对照返回一帧，supported=0、hardware=-1、extension=0。没有系统自动路由的证据。

每种格式各打开一次设备，按顺序解码 8 个亮度不同的 640×384 样本。宿主只接受与本地样本逐字节匹配的输入，同时轮询设备和输入连接，避免空闲输入槽抢在首帧完成前阻塞输出。NV12 平面从 DMA 映射发往访客并直接接收到目标像素缓冲，仍需经过套接字。验收时对照 `YUDI_SESSION` 的 queued、returned、recycled 和 `YUDI_ME` 的 good、total，异常或像素不符均返回非零。

`YDDecoder` 实现 MEVideoDecoder 接口。本地客户端传入 CMSampleBuffer 并使用 CVPixelBufferPool。仅覆盖单图和独立关键帧。没有安装系统扩展，系统提供的像素缓冲管理器、普通应用、帧间预测及 Main10 尚未通过该路径验证。`YUDI_VT` 单独记录系统 VideoToolbox 对同一样本的响应，硬件属性 -1 表示未取得该属性。
