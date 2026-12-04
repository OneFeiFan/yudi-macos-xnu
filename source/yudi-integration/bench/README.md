# bench

macOS 侧 Vulkan 渲染基准（MIT）。直接 `dlopen` Venus ICD（`VT_ICD`），离线渲染到 1280×800
（可配置），用三角形风暴测真实的 `Venus → Turnip → Adreno` 光栅路径。

- `render-bench.c` — 基准本体（自包含，无 Vulkan loader 依赖）
- `vert.vert` / `frag.frag` — 着色器（`glslangValidator -V` 编译为 `*.spv`）
- `build_render_bench.sh` — 交叉编译脚本（clang + `-target arm64-apple-macos26` + macOS SDK + `ld64.lld`）
- `examples/` — 跑分命令与参数记录

## 用法（访客内）

```sh
export VT_ICD=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks/libvulkan_virtio.dylib
./render-bench 1280 800 120 200000     # 宽 高 帧数 每帧三角形数
```

## 参考结果（yudi / Adreno 725）

| 三角形/帧 | FPS | 每帧 | 吞吐 |
|---|---|---|---|
| 50k | 171.4 | 5.84 ms | 8.6 Mtris/s |
| 100k | 120.0 | 8.33 ms | 12.0 Mtris/s |
| 200k | 75.7 | 13.20 ms | 15.1 Mtris/s |
| 400k | 54.3 | 18.40 ms | 21.7 Mtris/s |
| 1920×1200 @200k | 58.1 | 17.23 ms | 11.6 Mtris/s |
