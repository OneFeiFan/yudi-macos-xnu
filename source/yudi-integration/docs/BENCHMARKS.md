# 跑分

两类基准：访客 macOS 内（走真实使用路径 Venus）与 Linux 容器侧（原生 Turnip 对照）。
所有数字来自 yudi（SM8550 / Adreno 725, 16GB, 访客 macOS 27.2, 4 vCPU / 6GB）。

## 1. macOS 侧 Vulkan 光栅基准（render-bench）

自包含（`dlopen VT_ICD`，无需 Vulkan loader），离线渲染 1280×800，三角形风暴 + push constant
动画；每帧 `commit` 后等待 fence。源码与构建见 `bench/`。

```sh
export VT_ICD=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks/libvulkan_virtio.dylib
./render-bench 1280 800 120 200000     # 宽 高 帧数 三角形/帧
```

| 三角形/帧 | FPS | 每帧 | 吞吐 |
|---|---|---|---|
| 50 000 | 171.4 | 5.84 ms | 8.6 Mtris/s |
| 100 000 | 120.0 | 8.33 ms | 12.0 Mtris/s |
| 200 000 | 75.7 | 13.20 ms | 15.1 Mtris/s |
| 400 000 | 54.3 | 18.40 ms | 21.7 Mtris/s |
| 1920×1200 @200k | 58.1 | 17.23 ms | 11.6 Mtris/s |

设备串：`Virtio-GPU Venus (Turnip Adreno (TM) 725)`；颜色附件格式 B8G8R8A8_UNORM。
测量包含每帧一次 `vkQueueSubmit` + fence 等待（同步管线），不含初始化与着色器 JIT。

## 2. 访客 Vulkan 计算（venus-compute）

Mesa 自带计算样例（4,194,304 元素，每元素一次乘加）：

- 直接运行五轮：10.45 / 12.07 / 9.88 / 12.49 / 9.68 ms（均值 ≈ 10.9 ms）
- 脚本化五轮（含后台负载）：10.92 / 12.24 / 13.32 / 17.09 / 18.34 ms

## 3. Linux 容器对照（vkmark 2025.01）

在 Anland 显示的 Plasma 桌面里运行（原生 Turnip，不经过 Venus 翻译）：

| 场景 | FPS |
|---|---|
| vertex（device-local true/false） | 1819 / 1792 |
| texture（各向异性 0/16） | 1753 / 1776 |
| shading（gouraud / blinn-phong / phong / cel） | 1752 / 1685 / 1711 / 1722 |
| effect2d（edge / blur） | 1995 / 1666 |
| desktop / cube / clear | 4670 / 3415 / 2395 |
| **vkmark Score** | **2165** |

## 4. 显示

- XnuDisplay（1280×800）：帧拷贝均值约 1.5–1.9 ms，0 dropped；静止桌面约 1 fps 刷新，
  有变化时按 16 ms 节奏提交；
- macOS→Anland 桥（2x 缩放 2560×1600 拷贝）：约 66 FPS。

## 说明

- 闭源跑分（Geekbench 6/5）无法在本环境运行：首次启动的 EULA 模态窗在当前 XNU 上
  `EXC_BAD_ACCESS`（与 GPU 无关），供参考；
- 访客数字受后台进程影响有 ±30% 波动，建议至少跑 5 轮取中位数；
- 访客处于锁屏不影响任何基准（render-bench / venus-compute 走控制台与 Venus，不依赖 GUI 会话）。
