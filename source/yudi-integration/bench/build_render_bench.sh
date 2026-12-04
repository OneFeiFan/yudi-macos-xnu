#!/bin/bash
# SPDX-License-Identifier: MIT
# build_render_bench.sh - cross-build the macOS Vulkan render benchmark
set -u
TC=/path/to/yudi-workspace/projects/yudi-gki/kernel-sources/work/toolchains/mirror-2026-11-24/Droid-VM-macOS-DroidVM/toolchains
SDK=$TC/sdks/MacOSX26.1.sdk
CC=$TC/linux/bin26/target-clang
LLD=/usr/lib/llvm-21/bin/ld64.lld
W=/path/to/yudi-workspace/projects/yudi-macos-xnu/gpu/gpu-p2/darwin
cd "$W" || exit 1
glslangValidator -V vert.vert -o vert.spv > /tmp/glslang.log 2>&1 || { echo GLSL_VERT_FAIL; tail -20 /tmp/glslang.log; exit 1; }
glslangValidator -V frag.frag -o frag.spv > /tmp/glslang.log 2>&1 || { echo GLSL_FRAG_FAIL; tail -20 /tmp/glslang.log; exit 1; }
"$CC" -target arm64-apple-macos26 -isysroot "$SDK" -mlinker-version=711 -O2 \
  -I "$W/mesa/include" "$W/render-bench.c" -o "$W/render-bench" \
  --ld-path="$LLD" 2>&1 | head -20
ls -la "$W/render-bench" "$W/vert.spv" "$W/frag.spv" 2>/dev/null
file "$W/render-bench" 2>/dev/null
echo BUILD_RENDER_BENCH_DONE
