# yudi 共享显示与 Metal 完成回调

2026 年 12 月 13 日，在小米 Pad 6 Max 14 的 macOS 27.2 工作盘上完成一轮组合负载。初次启动遇到插件权限错误，原地修正后进入桌面。组合负载期间未再记录到 WindowServer 退出或合成超时。单轮结果不足以确认长期稳定性或帧率提升。

## 如何复现实测配置

1. 在 Anland 的自定义分辨率中设置 **1280 × 800**，让输出尺寸和当前访客桌面一致。测试没有改变 Android 系统分辨率。4K 指视频源的尺寸。显示桥仍对新帧做一次 GPU blit，Android 负责缩放到面板。
2. 让 Metal 插件和 M2V 运行库来自同一次构建。按[构建说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/BUILD-RUNTIME.md)准备配套组件。对照实际加载的文件和构建清单，再按[验收指南](VALIDATION.md)启动采集。
3. 使用[同一套组合负载](DEVICE-20261212.md)，Safari 本地压力页负载 150，种子 20261202。前 240 秒反复调整、最小化和恢复 Safari 与 Finder 窗口，叠加 22 秒 4K Main10。进入动态锁屏，静置、唤醒、解锁，再跑 90 秒 Safari 并播放第二段视频。

本轮使用本地构建的 arm64e 插件和 M2V，搭配 [8cbe066](https://github.com/OneFeiFan/yudi-macos-xnu/commit/8cbe0664e6364128a7aa5f8abea15ab127062292) 对应的宿主渲染代码。未更换 Android 内核。GitHub 上的源码更新和已有安装包分开发版。推送自动装配使用 [固定组件清单](../.github/kit-inputs.json)，要从当前分支重建全部配套组件，请手动运行 [Build yudi installation kit](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/.github/workflows/install-kit.yml)。本轮没有在空白设备上使用新生成的 Actions 包重新安装。

## 实现与边界

- 对没有待写回 IOSurface 的异步命令，XnuCpuMetal 直接通过 M2V 的完成通知执行回调和释放资源，省去插件另派工作线程阻塞等待的步骤。需要发布表面写入、显式等待或注册失败时仍保留相应的同步。插件与 M2V 新增的 C 接口须配套使用。
- 宿主按槽位和代次定位完成的 fence。对宿主独占且 GPU 只读的命令缓冲，去掉一次预读前的缓存处理，保留共享映射同步和提交前的最终发布。见[前一阶段的对照数据](DEVICE-20261213-IB.md)。
- XnuDisplay 保留访客桌面到共享源槽的复制。诊断按同一 IOSurface、版本、尺寸、行跨度和时间顺序，比较发布、复制前后和目标槽的抽样值。共享单拷贝仅描述显示桥。

## 实测

| 指标 | 首段 240 秒 | 解锁后 90 秒 |
|---|---:|---:|
| 页面帧 / WebGL 帧 | 641 / 355 | 269 / 174 |
| 页面错误 | 0 | 0 |
| 4K 视频 x420 IOSurface 帧 | 430 | 418 |
| 显示桥新帧间隔中位数 / P95 | 154.7 / 426.8 ms | 69.6 / 442.0 ms |
| vGPU 进程 CPU，单核为 100% | 21.36% | 22.50% |
| Android 整机 CPU | 42.1% | 41.9% |
| 宿主持有的去重 DMA-BUF 峰值 | 1,017.0 MiB | 1,058.8 MiB |

- 首段页面累计隐藏 39.72 秒。两段视频均播放到结束。锁屏海浪随时间变化，静置约 34 秒后停帧，点屏后继续更新并成功解锁。
- 采集窗口内连续 2,578 个新序号均为 `shared,1,0`，宿主上传为零。158 组抽样一致，其中一条从同一轮控制台记录补齐。每组只比较 64 个点，不能排除未采样位置的像素问题。
- KGSL 提交和退休各 17,950 次，抢占和完成各 132 次，未记录 GPU fault、IOMMU 页故障、BoMap 失败或页组拒绝。上轮锁屏合成超时和更早的一次像素采样不一致在本轮未复现。
- 宿主持有的 DMA-BUF 从 285.2 MiB 升至 1,058.8 MiB，退出 Safari 后回落到 450.3 MiB。仍高于起点。前一轮 240 秒的帧间隔中位数为 152.7 ms，P95 为 406.2 ms。窗口尺寸、前后台时间及访客负载存在差异，无法由这两轮推断回调改动带来的性能收益。

## 安装权限与离线回归

本地在 `umask 077` 下打包时，只有 root 能读取插件目录。签名校验成功后，WindowServer 仍无法读取插件。修正插件目录和文件权限后，在同一访客会话恢复桌面。Metal 与 M2V 的文件摘要均未变化。

构建脚本在归档前校正插件树的访问权限，安装器在首次安装、覆盖更新和同版重装时处理同一问题。三种路径已用[模拟目录测试](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tests/test_guest_permissions.py)检查。重新打包检查了文件内容与访问位，未在测试盘重复安装。另有 [M2V 回归用例](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/tests/m2v_native_completion.cpp)，在 Linux llvmpipe 上检查 64 个回调的顺序、32 次 blit、重复等待和异常释放。
