#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/../../out/glmark-native"}
mkdir -p "$out"
cd "$out"
sha=8fece3fc323b643644a525be163dc4931a4189971eda1de8ad4c1712c5db3d67
if ! test -f glmark.tar.gz; then
  curl -fL --retry 3 https://codeload.github.com/glmark2/glmark2/tar.gz/refs/tags/2023.01 -o glmark.tar.gz.part
  echo "$sha  glmark.tar.gz.part" | sha256sum -c -
  mv glmark.tar.gz.part glmark.tar.gz
fi
echo "$sha  glmark.tar.gz" | sha256sum -c -
build=$(mktemp -d "$PWD/build-XXXXXXXX")
trap 'rm -rf -- "$build"' EXIT
tar -xzf glmark.tar.gz -C "$build" --strip-components=1
(
  cd "$build"
  sed -i 's@#include <glad/gles2.h>@#include <GLES2/gl2.h>\n#include <GLES2/gl2ext.h>\n#define GLAD_API_PTR@' src/gl-headers.h
  mkdir shaders
  cp data/shaders/{conditionals*,loop*} shaders/
  ndk=${ANDROID_NDK_HOME:?Set ANDROID_NDK_HOME to NDK r27}
  if [[ -n ${CXX_ANDROID:-} ]]; then
    # Linux Clang with an NDK sysroot, including a Windows NDK mounted from WSL.
    root=("$ndk"/toolchains/llvm/prebuilt/*)
    res=("$root"/lib/clang/*)
    compiler=("$CXX_ANDROID" --target=aarch64-linux-android28 --sysroot="$root/sysroot" -resource-dir "$res" -rtlib=compiler-rt -unwindlib=libunwind -fuse-ld=lld)
  else
    compiler=("$ndk"/toolchains/llvm/prebuilt/*/bin/aarch64-linux-android28-clang++)
  fi
  "${compiler[@]}" -std=c++14 -O2 -DNDEBUG -DGLMARK2_USE_GLESv2=1 -DGLMARK_DATA_PATH='"."' \
     -Isrc -Isrc/libmatrix "$here/android.cpp" src/{gl-headers,gl-visual-config,options,scene,mesh}.cpp \
     src/scene-{grid,loop,conditionals}.cpp src/libmatrix/{log,mat,util,program,shader-source}.cc \
     -static-libstdc++ -lEGL -lGLESv2 -Wl,-z,max-page-size=16384 -o glmark-grid
)
mkdir -p android/shaders
cp "$build"/{COPYING,COPYING.SGI,glmark-grid} android/
cp "$build"/shaders/* android/shaders/
sha256sum android/glmark-grid android/shaders/*
