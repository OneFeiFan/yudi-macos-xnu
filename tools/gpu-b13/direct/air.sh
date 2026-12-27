#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$src/../../.." && pwd)
out=$(realpath -m "${1:?usage: air.sh NEW_OUT CACHE [--arm64 | --library | --model-minimal]}")
cache=$(realpath -m "${2:?compiler cache directory}")
rev=d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5
sha=022f75590c845780c59a5c19867cdf2016ede6b188037e5f4335daa27ef5f343
mkdir -p "$cache"
mkdir "$out"
archive="$cache/$rev.tgz"
if ! test -f "$archive"; then
    tmp=$(mktemp "$cache/.air.XXXXXXXX")
    trap 'rm -f "$tmp"' EXIT
    curl -fsSL --retry 3 --retry-all-errors "https://codeload.github.com/steelbrain/metal2vulkan/tar.gz/$rev" -o "$tmp"
    echo "$sha  $tmp" | sha256sum -c -
    mv "$tmp" "$archive"
fi
echo "$sha  $archive" | sha256sum -c -
cd "$out"
mkdir upstream rust
base="metal2vulkan-$rev"
validation=crates/metal2vulkan-validation
tar -zxf "$archive" --strip-components=1 -C upstream "$base/Cargo.toml" \
    "$base/crates/metal2vulkan" "$base/crates/metal2vulkan-air" \
    "$base/$validation/profiles/vk12-floor.json" \
    "$base/$validation/fixtures/public/engine/alv_levels.ll" \
    "$base/$validation/fixtures/public/engine/alv_levels.metal" \
    "$base/$validation/fixtures/public/engine/cfb_depth_never.ll" \
    "$base/$validation/fixtures/public/engine/cfb_depth_never.metal"
overlay=source/xnulinux/gpu/xnu-cpu-metal/src/m2v-vendor-local/crates/metal2vulkan/src/device
cp "$root/$overlay"/{derive,description,driver_facts,function_storage}.rs upstream/crates/metal2vulkan/src/device/
cp "$src/air.rs" "$src/server-air.rs" "upstream/$validation/profiles/vk12-floor.json" rust/
cp "$src/air.toml" rust/Cargo.toml
cp "$src/air.lock" rust/Cargo.lock
llvm-as-21 "upstream/$validation/fixtures/public/engine/cfb_depth_never.ll" -o red.air
llvm-as-21 "upstream/$validation/fixtures/public/engine/alv_levels.ll" -o alv.air
if [[ ${3:-} == --model-minimal ]]; then
    export CARGO_INCREMENTAL=0 CARGO_PROFILE_DEV_DEBUG=0 CARGO_PROFILE_DEV_OPT_LEVEL=0
    (cd rust; cargo +nightly-2026-11-24 --config 'profile.dev.package.metal2vulkan.codegen-units=256' \
        build --locked -j1 --features server)
    cp rust/target/debug/libyudi_tu_air.a .
    exit
fi
arch=()
prefix=
if [[ ${3:-} == --arm64 ]]; then
    arch=(--target aarch64-unknown-linux-gnu -Zbuild-std=std,panic_unwind)
    prefix=aarch64-unknown-linux-gnu/
fi
if [[ ${YUDI_TU_SERVER:-0} == 1 ]]; then
    arch+=(--features server)
fi
# Match the B13 host build. Passing the absolute output directory in
# RUSTFLAGS changes Cargo dependency identities before rustc remaps paths.
export CARGO_PROFILE_RELEASE_TRIM_PATHS=all CARGO_INCREMENTAL=0
(cd rust; cargo +nightly-2026-11-24 build --locked --release -j"${JOBS:-5}" "${arch[@]}")
cp "rust/target/${prefix}release/libyudi_tu_air.a" .
if [[ -z $prefix && ${3:-} != --library ]]; then
    cc -O2 -Wall -Werror "$src/check-air.c" libyudi_tu_air.a -lm -ldl -pthread -o check-air
    ./check-air red.air
    for stage in vs fs; do
        spirv-val --target-env vulkan1.2 "$stage.spv"
    done
fi
